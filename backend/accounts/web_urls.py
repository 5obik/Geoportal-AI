from django.contrib.auth import views as auth_views
from django.urls import path

from accounts.views import delete_account_view, register_view

app_name = "accounts_web"

urlpatterns = [
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="accounts/login.html",
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", register_view, name="register"),
    path("delete/", delete_account_view, name="delete-account"),
]
