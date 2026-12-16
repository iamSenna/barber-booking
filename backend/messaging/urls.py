from django.urls import path

from . import portal
from .agent import panel

urlpatterns = [
    path("conversations", panel.Conversations.as_view()),
    path("conversations/<int:pk>/control", panel.Handle.as_view()),
    path("auth/code", portal.RequestCode.as_view()),
    path("auth/code/verify", portal.VerifyCode.as_view()),
    path("bookings/me", portal.MyBookings.as_view()),
    path("bookings/me/<int:pk>/cancel", portal.CancelMine.as_view()),
    path("bookings/me/<int:pk>/reschedule", portal.MoveMine.as_view()),
    path("bookings/me/<int:pk>/send-link", portal.MyLink.as_view()),
    path("me/reminders", portal.ReminderPreference.as_view()),
]
