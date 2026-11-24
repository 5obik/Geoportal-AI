from django.urls import path

from gis.views import areas_partial_view, osm_tile_proxy

app_name = "gis_web"

urlpatterns = [
    path("partials/areas/", areas_partial_view, name="areas-partial"),
    path("tiles/<int:z>/<int:x>/<int:y>.png", osm_tile_proxy, name="osm-tile"),
]
