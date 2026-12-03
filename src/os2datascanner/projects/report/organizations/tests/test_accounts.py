# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import datetime
import pytest

from django.utils import timezone
from django.contrib.auth import get_user_model
from django.db.utils import IntegrityError

from ..models.account import StatusChoices, Account
from ..models.position import Position
from ...reportapp.models.documentreport import DocumentReport
from ...reportapp.models.scanner_reference import ScannerReference
from .utilities import make_matched_document_reports_for


@pytest.mark.django_db
class TestAccount:

    def test_save_with_no_new_matches_and_some_handled(
            self, egon_email_alias, egon_remediator_alias, egon_account):
        """If a user has not recently had new matches, their status should be
        'OK'."""

        handled_matches = 6
        all_matches = 10

        # Make documentreport that are > 3 weeks old.
        make_matched_document_reports_for(
            egon_email_alias,
            handled=handled_matches,
            amount=all_matches,
            created=timezone.now() -
            datetime.timedelta(
                days=100))

        # Matches related to a remediator should be ignored:
        make_matched_document_reports_for(egon_remediator_alias, handled=5, amount=10)

        assert egon_account.match_count == all_matches - handled_matches
        egon = Account.objects.all().with_status().get(pk=egon_account.pk)
        assert egon.handle_status == StatusChoices.OK

    @pytest.mark.parametrize("handled_num,all_num,status", [
        (100, 100, StatusChoices.GOOD),
        (0, 0, StatusChoices.GOOD),
        (0, 100, StatusChoices.BAD),
        (25, 100, StatusChoices.BAD),
        (50, 100, StatusChoices.BAD),
        (75, 100, StatusChoices.OK),
        (99, 100, StatusChoices.OK),
    ])
    def test_save_with_some_new_matches_and_some_handled(
            self, egon_account, egon_email_alias, handled_num, all_num, status):
        """If a user has not handled at least 75% of their matches the past
        3 weeks, their status should be 'BAD', otherwise it should be 'OK'.
        If the user has no matches at all, their status should be 'GOOD'."""

        make_matched_document_reports_for(egon_email_alias, handled=handled_num, amount=all_num)

        assert all_num-handled_num == egon_account.match_count
        egon = Account.objects.all().with_status().get(pk=egon_account.pk)
        assert egon.handle_status == status

    def test_save_with_no_new_matches_and_no_handled(self, egon_account, egon_email_alias):
        """If a user has not handled any matches, their status should be 'BAD',
        even if none of their matches are new."""

        # Egon has not done anything
        handled = 0
        all_matches = 10
        make_matched_document_reports_for(
            egon_email_alias,
            handled=handled,
            amount=all_matches,
            created=timezone.now() -
            datetime.timedelta(
                days=100))

        assert all_matches-handled == egon_account.match_count
        egon = Account.objects.all().with_status().get(pk=egon_account.pk)
        assert egon.handle_status == StatusChoices.BAD

    @pytest.mark.parametrize("handled_num,all_num,status", [
        (100, 100, StatusChoices.GOOD),
        (0, 0, StatusChoices.GOOD),
        (0, 100, StatusChoices.BAD),
        (25, 100, StatusChoices.BAD),
        (50, 100, StatusChoices.BAD),
        (75, 100, StatusChoices.OK),
        (99, 100, StatusChoices.OK),
    ])
    def test_status_label(
            self, egon_account, egon_email_alias, handled_num, all_num, status):
        """After using with_status the label describing the users status should be available
        using status_label."""

        make_matched_document_reports_for(egon_email_alias, handled=handled_num, amount=all_num)

        egon = Account.objects.all().with_status().get(pk=egon_account.pk)
        assert egon.status_label == status.label

    def test_status_label_raises_error(self, egon_account):
        """Using the status_label property should raise an AttributeError
        when used before with_status"""

        with pytest.raises(AttributeError):
            egon_account.status_label

    @pytest.mark.parametrize('num_weeks', [
        (-3),
        (0),
        (10),
        (104),
        (None)
    ])
    def test_count_matches_by_week_format(self, num_weeks, egon_account):
        """The count_matches_by_week-method should return a list of dicts with
        the following structure:
        [
            {
                "weeknum": <int>,
                "matches": <int>,
                "new": <int>,
                "handled": <int>
            },
            { ... }
        ]
        """

        if num_weeks is None:
            weekly_matches = egon_account.count_matches_by_week()
        elif num_weeks < 1:
            with pytest.raises(ValueError):
                egon_account.count_matches_by_week(weeks=num_weeks)
            return
        else:
            weekly_matches = egon_account.count_matches_by_week(weeks=num_weeks)

        assert len(weekly_matches) == num_weeks or 52
        for key in ("weeknum", "matches", "new", "handled"):
            assert key in weekly_matches[0].keys()

    def test_account_count_matches_by_week_created_none(self, egon_email_alias, egon_account):
        """Test the Account.count_matches_by_week-method with a report without
        a created timestamp, to make sure the method does not break."""
        make_matched_document_reports_for(egon_email_alias, handled=0, amount=1, created=None)
        weekly_matches = egon_account.count_matches_by_week(weeks=1)

        assert weekly_matches[0]["matches"] == 1

    def test_account_count_matches_from_ten_to_one_to_zero(self, egon_email_alias, egon_account):
        all_matches = 10
        handled = 0
        make_matched_document_reports_for(egon_email_alias, handled=handled, amount=all_matches)

        # Assert
        assert egon_account.match_count == all_matches

        # Handle 9/10

        DocumentReport.objects.filter(alias_relations=egon_email_alias).update(resolution_status=0)
        dr = DocumentReport.objects.filter(alias_relations=egon_email_alias).first()
        dr.resolution_status = None
        dr.save()

        # Assert
        assert egon_account.match_count == 1

        # Handle all matches
        DocumentReport.objects.filter(alias_relations=egon_email_alias).update(resolution_status=0)

        # Assert
        assert egon_account.match_count == 0

    def test_account_withheld_matches_from_ten_to_one_to_zero(self, egon_email_alias, egon_account):
        all_matches = 10
        handled = 0
        make_matched_document_reports_for(egon_email_alias, handled=handled, amount=all_matches)

        # Mark Egon's matches as withheld
        DocumentReport.objects.filter(alias_relations=egon_email_alias).update(
            only_notify_superadmin=True)

        # Assert
        assert egon_account.withheld_matches == 10
        assert egon_account.match_count == 0

        # Distribute 9 of  Egon's matches
        DocumentReport.objects.filter(alias_relations=egon_email_alias).update(
            only_notify_superadmin=False)
        dr = DocumentReport.objects.filter(alias_relations=egon_email_alias).first()
        dr.only_notify_superadmin = True
        dr.save()

        # Assert
        assert egon_account.withheld_matches == 1
        assert egon_account.match_count == 9

        # Distribute last one
        DocumentReport.objects.filter(alias_relations=egon_email_alias,
                                      only_notify_superadmin=True).update(
            only_notify_superadmin=False)

        # Assert, nothing should be withheld
        assert egon_account.withheld_matches == 0
        assert egon_account.match_count == 10

    @pytest.mark.parametrize('all_matches,false_positives,rate', [
        (0, 0, 0),
        (10, 0, 0),
        (10, 3, 0.3),
        (10, 10, 1.0)
    ])
    def test_account_false_positive_rate(
            self,
            egon_email_alias,
            egon_account,
            olsenbanden_organization,
            all_matches,
            false_positives,
            rate):

        make_matched_document_reports_for(egon_email_alias, handled=all_matches, amount=all_matches)
        for report in DocumentReport.objects.filter(
                alias_relations=egon_email_alias)[:false_positives]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        assert egon_account.false_positive_rate == rate

    def test_account_false_positive_rate_wrong_org(
            self,
            egon_email_alias,
            egon_account,
            olsenbanden_organization,
            marvel_organization):

        make_matched_document_reports_for(
            egon_email_alias,
            handled=7,
            amount=7,
            organization=olsenbanden_organization,
            scanner_pk=1,
        )
        make_matched_document_reports_for(
            egon_email_alias,
            handled=9,
            amount=9,
            organization=marvel_organization,
            scanner_pk=2,
        )

        for report in ScannerReference.objects.get(scanner_pk=1).document_reports.all()[:3]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        for report in ScannerReference.objects.get(scanner_pk=2).document_reports.all()[:4]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        assert egon_account.false_positive_rate == 3 / 7

    @pytest.mark.parametrize('all_matches,false_positives', [
        (0, 0),
        (10, 0),
        (10, 3),
        (10, 10)
    ])
    def test_account_with_fp_ratio(
            self,
            egon_email_alias,
            egon_account,
            olsenbanden_organization,
            all_matches,
            false_positives):
        """When using the queryset method `with_fp_ratio` we should get the same value as
        when using `false_positive_rate`."""

        make_matched_document_reports_for(egon_email_alias, handled=all_matches, amount=all_matches)
        for report in DocumentReport.objects.filter(
                alias_relations=egon_email_alias)[:false_positives]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        annotated_egon = Account.objects.all().with_fp_ratio().get(pk=egon_account.pk)
        assert egon_account.false_positive_rate == annotated_egon.fp_ratio

    @pytest.mark.django_db(transaction=True)
    def test_account_username_org_constraint(self, olsenbanden_organization, egon_account):
        with pytest.raises(IntegrityError):
            Account.objects.create(
                username=egon_account.username,
                organization=olsenbanden_organization
            )

    @pytest.mark.django_db(transaction=True)
    def test_failed_create_leaves_no_user(self, olsenbanden_organization, egon_account):
        user_count = get_user_model().objects.count()

        with pytest.raises(IntegrityError):
            Account.objects.create(
                username=egon_account.username,
                organization=olsenbanden_organization
            )

        assert get_user_model().objects.count() == user_count

    def test_account_unhandled_results_equals_match_count(
            self, egon_email_alias, egon_account):
        """Using with_result_stats on a queryset of Accounts should give the same value for
        unhandled_results as using the property match_count."""
        # Arrange
        make_matched_document_reports_for(egon_email_alias, handled=6, amount=10)

        qs = Account.objects.filter(pk=egon_account.pk)
        assert qs.count() == 1

        # Act
        qs = qs.with_result_stats()

        # Assert
        assert qs.first().unhandled_results == egon_account.match_count

    def test_account_unhandled_results_remediator_alias(
            self, egon_email_alias, egon_remediator_alias, egon_account):
        """Using with_result_stats on a queryset of Accounts should give the same value for
        unhandled_results as using the property match_count,
        both of which ignoring matches from remediator aliases."""
        # Arrange
        make_matched_document_reports_for(egon_email_alias, handled=6, amount=10)
        make_matched_document_reports_for(egon_remediator_alias, handled=5, amount=10)

        qs = Account.objects.filter(pk=egon_account.pk)
        assert qs.count() == 1

        # Act
        qs = qs.with_result_stats()

        # Assert
        assert qs.first().unhandled_results == egon_account.match_count

    def test_account_unhandled_results_shared_alias(
            self, egon_email_alias, egon_shared_email_alias, egon_account):
        """Using with_result_stats on a queryset of Accounts should give the same value for
        unhandled_results as using the property match_count,
        both of which ignoring matches from shared aliases."""
        # Arrange
        make_matched_document_reports_for(egon_email_alias, handled=6, amount=10)
        make_matched_document_reports_for(egon_shared_email_alias, handled=5, amount=10)

        qs = Account.objects.filter(pk=egon_account.pk)
        assert qs.count() == 1

        # Act
        qs = qs.with_result_stats()

        # Assert
        assert qs.first().unhandled_results == egon_account.match_count

    def test_account_unhandled_results_distinct(
            self, egon_email_alias, egon_sid_alias, egon_account):
        """Using with_result_stats on a queryset of Accounts should give the same value for
        unhandled_results as using the property match_count,
        both of which ignoring duplicate matches in case of multiple aliases."""
        # Arrange
        make_matched_document_reports_for(egon_email_alias, handled=6, amount=10)
        make_matched_document_reports_for(egon_sid_alias, handled=5, amount=8)

        qs = Account.objects.filter(pk=egon_account.pk)
        assert qs.count() == 1

        # Act
        qs = qs.with_result_stats()

        # Assert
        assert qs.first().unhandled_results == egon_account.match_count

    def test_account_unhandled_results_different_org(
            self, egon_email_alias, egon_account, marvel_organization):
        """Using with_result_stats on a queryset of Accounts should give the same value for
        unhandled_results as using the property match_count,
        both of which ignoring matches with from other organizations."""
        # Arrange
        make_matched_document_reports_for(
            egon_email_alias,
            handled=6,
            amount=10,
            organization=marvel_organization,
        )

        qs = Account.objects.filter(pk=egon_account.pk)
        assert qs.count() == 1

        # Act
        qs = qs.with_result_stats()

        # Assert
        assert qs.first().unhandled_results == egon_account.match_count

    def test_account_is_account_manager_true_two_accounts(self, egon_account, benny_account,
                                                          kjeld_account):
        """The 'is_account_manager'-method should return True if the account is the manager of one
        or more accounts through the 'managed_accounts'-field."""
        # Egon manages Benny and Kjeld
        benny_account.manager = egon_account
        benny_account.save()
        kjeld_account.manager = egon_account
        kjeld_account.save()

        assert egon_account.is_account_manager

    def test_account_is_account_manager_true_one_account(self, egon_account, benny_account):
        """The 'is_account_manager'-method should return True if the account is the manager of one
        or more accounts through the 'managed_accounts'-field."""
        # Egon manages Benny
        benny_account.manager = egon_account
        benny_account.save()

        assert egon_account.is_account_manager

    def test_account_is_account_manager_false(self, kjeld_account):
        """The 'is_account_manager'-method should return False if the account is not the manager of
        one or more accounts through the 'managed_accounts'-field."""
        # Kjeld does not manage anyone.
        kjeld_account.managed_accounts.clear()

        assert not kjeld_account.is_account_manager

    def test_account_is_unit_manager_true(self, egon_account, olsenbanden_ou):
        """The 'is_unit_manager'-method should return True if the account has a manager-role
        position in one or more organizational units."""
        # Egon is a manager for Olsen-banden.
        Position.managers.get_or_create(account=egon_account, unit=olsenbanden_ou)

        assert egon_account.is_unit_manager

    def test_account_is_unit_manager_false(self, egon_account, olsenbanden_ou):
        """The 'is_unit_manager'-method should return False if the account has no manager-role
        position in one or more organizational units."""
        # Egon is an employee for Olsen-banden.
        Position.employees.get_or_create(account=egon_account, unit=olsenbanden_ou)

        assert not egon_account.is_unit_manager

    def test_account_is_manager_true_account(self, egon_account, benny_account):
        """The 'is_manager'-method should return True if the account is the direct manager of
        another account."""
        # Egon manages Benny
        benny_account.manager = egon_account
        benny_account.save()

        assert egon_account.is_manager

    def test_account_is_manager_true_unit(self, egon_account, olsenbanden_ou):
        """The 'is_manager'-method should return True if the account has a manager-role Position
        related to an OU."""
        # Egon is a manager for Olsen-banden.
        Position.managers.get_or_create(account=egon_account, unit=olsenbanden_ou)

        assert egon_account.is_manager

    def test_account_is_manager_true_unit_and_account(self, egon_account, olsenbanden_ou,
                                                      benny_account):
        """The 'is_manager'-method should return True if the account has a manager-role Position
        related to an OU and is a direct manager for another account."""
        # Egon is a manager for Olsen-banden.
        Position.managers.get_or_create(account=egon_account, unit=olsenbanden_ou)

        # Egon manages Benny
        benny_account.manager = egon_account
        benny_account.save()

        assert egon_account.is_manager

    def test_account_is_manager_false(self, kjeld_account, olsenbanden_ou, benny_account):
        """The 'is_manager'-method should return False if the account is neither a direct manager
        for another account or has a manager-role position in an OU."""
        # Egon is an employee for Olsen-banden.
        Position.employees.get_or_create(account=kjeld_account, unit=olsenbanden_ou)

        # Kjeld does not manage anyone.
        kjeld_account.managed_accounts.clear()

        assert not kjeld_account.is_manager

    def test_account_scanners_remediator_for(
            self,
            egon_account,
            egon_remediator_alias,
            scan_olsenbanden_org,
            scan_kun_egon):
        """An account with an remediator alias pointing at a scanner,
        is a remediator for that scanner."""
        # Arrange
        egon_remediator_alias._value = scan_olsenbanden_org.scanner_pk
        egon_remediator_alias.save()

        # Act
        scanners = egon_account.scanners_remediator_for

        # Assert
        assert scanners.count() == 1
        assert scan_olsenbanden_org in scanners
        assert scan_kun_egon not in scanners

    def test_account_scanners_remediator_for_wrong_org(
            self, egon_account, egon_remediator_alias, scan_marvel):
        """An account with an remediator alias pointing at a scanner,
        is not a remediator for that scanner, if it comes from a different org."""
        # Arrange
        egon_remediator_alias._value = scan_marvel.scanner_pk
        egon_remediator_alias.save()

        # Act
        scanners = egon_account.scanners_remediator_for

        # Assert
        assert scanners.count() == 0
        assert scan_marvel not in scanners

    def test_account_scanners_remediator_for_universal_remediator(
            self,
            egon_account,
            egon_remediator_alias,
            scan_olsenbanden_org,
            scan_kun_egon,
            scan_marvel):
        """A universal remediator (_value=0) is remediator for every scan in their organization."""
        # Act
        scanners = egon_account.scanners_remediator_for

        # Assert
        assert scanners.count() == 2
        assert scan_olsenbanden_org in scanners
        assert scan_kun_egon in scanners
        assert scan_marvel not in scanners


@pytest.mark.django_db
class TestUserAccountConnection:
    """Creating or interacting with an account should also create or alter a User."""

    def test_create_account_and_user(self, olsenbanden_organization):
        account = Account.objects.create(
            username="manden_med_planen",
            first_name="Egon",
            last_name="Olsen",
            is_superuser=True,
            organization=olsenbanden_organization
        )

        user = account.user

        assert user.username == str(account.pk)
        assert user.first_name == account.first_name
        assert user.last_name == account.last_name
        assert user.is_superuser == account.is_superuser

    def test_same_username_in_two_organizations(
            self, olsenbanden_organization, marvel_organization):
        egon = Account.objects.create(
            username="egon", organization=olsenbanden_organization)
        [other_egon] = Account.objects.bulk_create([
            Account(username="egon", organization=marvel_organization)])

        assert egon.user != other_egon.user
        assert get_user_model().objects.filter(account__username="egon").count() == 2

    def test_create_empty_account_and_user(self, olsenbanden_organization):
        account = Account.objects.create(
            username="username_mc_username",
            organization=olsenbanden_organization
        )

        user = account.user

        assert user.first_name == ""
        assert user.last_name == ""
        assert user.is_superuser is False

    # @pytest.mark.parametrize('field,value', [
    #     ('first_name', 'Jan'),
    #     ('last_name', 'Egeland'),
    #     ('username', 'super_muscle_pumping_crying_god'),
    #     ('is_superuser', True)
    # ])
    # def test_alter_account_and_user(self, egon_account, field, value):
    #     # This does not actually happen -- should it?
    #     setattr(egon_account, field, value)
    #     egon_account.save()

    #     user = egon_account.user
    #     assert getattr(user, field) == value

    def test_delete_user_with_account(self, egon_account):
        user_pk = egon_account.user.pk

        egon_account.delete()

        assert not get_user_model().objects.filter(pk=user_pk).exists()

    def test_bulk_create_account_and_user(self, olsenbanden_organization):
        accounts = Account.objects.bulk_create([
            Account(
                username='manden_med_planen',
                first_name='Egon',
                last_name='Olsen',
                is_superuser=True,
                organization=olsenbanden_organization
            )
        ])

        account = accounts[0]

        user = account.user

        assert user.username == str(account.pk)
        assert user.first_name == account.first_name
        assert user.last_name == account.last_name
        assert user.is_superuser == account.is_superuser

    def test_bulk_create_empty_account_and_user(self, olsenbanden_organization):
        accounts = Account.objects.bulk_create([
            Account(
                username='username_mc_username',
                organization=olsenbanden_organization
            )
        ])

        account = accounts[0]

        user = account.user

        assert user.first_name == ""
        assert user.last_name == ""
        assert user.is_superuser is False

    @pytest.mark.parametrize('field,value', [
        ('first_name', 'Jan'),
        ('last_name', 'Egeland'),
        ('is_superuser', True)
    ])
    def test_bulk_update_account_and_user(self, egon_account, field, value):
        setattr(egon_account, field, value)

        Account.objects.bulk_update([egon_account], fields=[field])

        user = egon_account.user
        assert getattr(user, field) == value

    def test_bulk_update_username_keeps_user(self, egon_account):
        user = egon_account.user
        egon_account.username = "super_muscle_pumping_crying_god"

        Account.objects.bulk_update([egon_account], fields=["username"])

        user.refresh_from_db()
        assert user.username == str(egon_account.pk)

    def test_bulk_update_empty_account_and_user(self, olsenbanden_organization):
        account = Account.objects.create(
            username="username_mc_username",
            organization=olsenbanden_organization
        )

        account.username = "new_username"

        Account.objects.bulk_update([account], fields=['username'])

        user = account.user

        assert user.first_name == ""
        assert user.last_name == ""
        assert user.is_superuser is False
