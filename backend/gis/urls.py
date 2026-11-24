from rest_framework.routers import DefaultRouter

from gis.views import AnalysisSelectionViewSet, UserAreaViewSet

app_name = "gis"

router = DefaultRouter()
router.register("areas", UserAreaViewSet, basename="user-area")
router.register("selections", AnalysisSelectionViewSet, basename="analysis-selection")

urlpatterns: list = [*router.urls]
