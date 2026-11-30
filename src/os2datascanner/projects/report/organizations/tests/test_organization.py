# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest

from .utilities import make_matched_document_reports_for
from ...reportapp.models.documentreport import DocumentReport
from ..models import Organization


@pytest.mark.django_db
class TestOrganization:

    @pytest.mark.parametrize("egon_matches,benny_matches,egon_fp,benny_fp,rate", [
        (0, 0, 0, 0, 0),
        (10, 0, 10, 0, 1.0),
        (10, 0, 1, 0, 0.1),
        (10, 10, 5, 1, 0.3),
        (10, 20, 10, 1, 11/30),
    ])
    def test_false_positive_rate(
            self,
            egon_email_alias,
            benny_email_alias,
            olsenbanden_organization,
            egon_matches,
            benny_matches,
            egon_fp,
            benny_fp,
            rate):
        make_matched_document_reports_for(
            egon_email_alias,
            handled=egon_matches,
            amount=egon_matches,
            organization=olsenbanden_organization,
        )
        make_matched_document_reports_for(
            benny_email_alias,
            handled=benny_matches,
            amount=benny_matches,
            organization=olsenbanden_organization,
        )

        for report in DocumentReport.objects.filter(alias_relations=benny_email_alias)[:benny_fp]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        for report in DocumentReport.objects.filter(alias_relations=egon_email_alias)[:egon_fp]:
            report.resolution_status = DocumentReport.ResolutionChoices.FALSE_POSITIVE
            report.save()

        assert olsenbanden_organization.false_positive_rate == rate

    def test_save_generates_slug(self):
        organization = Organization.objects.create(name="Baldur's Gate")

        assert organization.slug == "baldurs-gate"

    def test_save_keeps_synced_slug(self):
        organization = Organization.objects.create(name="Baldur's Gate", slug="flaming-fist")

        assert organization.slug == "flaming-fist"
