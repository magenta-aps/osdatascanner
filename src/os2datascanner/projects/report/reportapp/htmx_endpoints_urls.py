# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django.urls import path

from .views.report_views import (
    HandleMatchView, MassHandleView, OpenMatchView, ShowMoreMatchesView,
    DistributeMatchesView, DeclineOwnershipView, ReturnOwnershipView)
from .views.delete_views import (
    DeleteMailView, MassDeleteMailView,
    DeleteFileView, MassDeleteFileView,
    DeleteSMBFileView, MassDeleteSMBFileView,
    DeleteEWSMailView, MassDeleteEWSMailView,
    DeleteGmailView, MassDeleteGmailView,
    DeleteGoogleDriveView, MassDeleteGoogleDriveView, DeleteEWSCalendarView,
    MassDeleteEWSCalendarView, DeleteMSGraphCalendarView, MassDeleteMSGraphCalendarView)

urlpatterns = [
    path('handle_match/<int:pk>/', HandleMatchView.as_view(), name='handle-match'),
    path('mass_handle/', MassHandleView.as_view(), name='mass-handle'),
    path('open_match/<int:pk>/', OpenMatchView.as_view(), name='open-match'),
    path('show_more_matches/<int:pk>/', ShowMoreMatchesView.as_view(), name='show-more-matches'),
    path('distribute/', DistributeMatchesView.as_view(), name='distribute'),
    path('decline_ownership/<int:pk>/', DeclineOwnershipView.as_view(), name='decline-ownership'),
    path('return_ownership/<int:pk>/', ReturnOwnershipView.as_view(), name='return-ownership'),
    path('delete_mail/<int:pk>', DeleteMailView.as_view(), name='delete-mail'),
    path('mass_delete_mail/', MassDeleteMailView.as_view(), name="mass-delete-mail"),
    path('delete_file/<int:pk>', DeleteFileView.as_view(), name="delete-file"),
    path('mass_delete_file/', MassDeleteFileView.as_view(), name="mass-delete-file"),
    path('delete_smb_file/<int:pk>', DeleteSMBFileView.as_view(), name="delete-smb-file"),
    path('mass_delete_smb_file/', MassDeleteSMBFileView.as_view(), name="mass-delete-smb-file"),
    path('delete_ews_mail/<int:pk>', DeleteEWSMailView.as_view(), name="delete-ews-mail"),
    path('mass_delete_ews_mail/', MassDeleteEWSMailView.as_view(), name="mass-delete-ews-mail"),
    path('delete_ews_calendar/<int:pk>', DeleteEWSCalendarView.as_view(),
         name="delete-ews-calendar"),
    path('mass_delete_ews_calendar/', MassDeleteEWSCalendarView.as_view(),
         name="mass-delete-ews-calendar"),
    path('delete_msgraph_calendar/<int:pk>', DeleteMSGraphCalendarView.as_view(),
         name="delete-msgraph-calendar"),
    path('mass_delete_msgraph_calendar/', MassDeleteMSGraphCalendarView.as_view(),
         name="mass-delete-msgraph-calendar"),
    path('delete_gmail/<int:pk>', DeleteGmailView.as_view(), name="delete-gmail"),
    path('mass_delete_gmail/', MassDeleteGmailView.as_view(), name="mass-delete-gmail"),
    path('delete_gdrive/<int:pk>',
         DeleteGoogleDriveView.as_view(), name="delete-gdrive"),
    path('mass_delete_gdrive/',
         MassDeleteGoogleDriveView.as_view(), name="mass-delete-gdrive"),
    ]
