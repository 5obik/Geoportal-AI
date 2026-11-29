# from django.shortcuts import render
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required

# from django.contrib.auth.forms import UserCreationForm
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.forms import SoftPasswordUserCreationForm
from accounts.serializers import UserSerializer

# Create your views here.


class MeView(APIView):
    """Widok API zwracający profil lub trwale usuwający konto zalogowanego użytkownika.

    API view returning profile details or permanently deleting the authenticated user.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Profil zalogowanego użytkownika",
        responses={200: UserSerializer},
    )
    def get(self, request):
        """Zwraca dane profilu aktualnie uwierzytelnionego użytkownika.

        Return profile data for the currently authenticated user.
        """
        serializer = UserSerializer(request.user)
        return Response(serializer.data)

    @extend_schema(
        summary="Trwałe usunięcie konta użytkownika",
        responses={204: None},
    )
    def delete(self, request):
        """Wylogowuje i trwale usuwa konto zalogowanego użytkownika wraz z danymi.

        Log out and permanently delete the authenticated user and all owned data.
        """
        user = request.user
        logout(request)
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def register_view(request):
    """Rejestruje nowe konto użytkownika i od razu loguje je w aplikacji.

    Register a new user account and log the user in immediately.
    """
    if request.user.is_authenticated:
        return redirect("home")

    if request.method == "POST":
        form = SoftPasswordUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            if form.password_warnings:
                details = " ".join(form.password_warnings)
                messages.warning(
                    request,
                    f"Konto utworzone, ale użyte hasło jest proste: {details}",
                )
            return redirect("home")
    else:
        form = SoftPasswordUserCreationForm()

    return render(request, "accounts/register.html", {"form": form})


@login_required
@require_POST
def delete_account_view(request):
    """Trwale usuwa zalogowanego użytkownika oraz wszystkie powiązane z nim dane.

    Permanently delete the authenticated user and all user-owned data.
    """
    user = request.user
    logout(request)
    user.delete()
    messages.info(
        request,
        "Konto oraz wszystkie Twoje dane (obszary, selekcje i czaty) zostały usunięte.",
    )
    return redirect("accounts_web:login")
