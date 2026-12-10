from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import (
    AvailabilityExceptionViewSet,
    AvailabilityViewSet,
    BookingViewSet,
    SlotDaysView,
    SlotsView,
)

router = SimpleRouter(trailing_slash=False)
router.register("bookings", BookingViewSet, basename="scheduling-booking")
router.register(
    "scheduling/availabilities", AvailabilityViewSet, basename="scheduling-availability"
)
router.register(
    "scheduling/availability-exceptions",
    AvailabilityExceptionViewSet,
    basename="scheduling-availability-exception",
)

urlpatterns = [
    path("slots", SlotsView.as_view(), name="scheduling-slots"),
    path("slots/days", SlotDaysView.as_view(), name="scheduling-slot-days"),
    *router.urls,
]
