from rest_framework.routers import SimpleRouter

from .views import ProfessionalViewSet, ServiceViewSet

router = SimpleRouter(trailing_slash=False)
router.register("catalog/professionals", ProfessionalViewSet, basename="catalog-professional")
router.register("catalog/services", ServiceViewSet, basename="catalog-service")

urlpatterns = router.urls
