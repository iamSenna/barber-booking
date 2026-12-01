from rest_framework.routers import SimpleRouter

from .views import AvailabilityExceptionViewSet, AvailabilityViewSet

router = SimpleRouter(trailing_slash=False)
router.register(
    "scheduling/availabilities", AvailabilityViewSet, basename="scheduling-availability"
)
router.register(
    "scheduling/availability-exceptions",
    AvailabilityExceptionViewSet,
    basename="scheduling-availability-exception",
)

urlpatterns = router.urls
