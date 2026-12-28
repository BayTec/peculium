from django.contrib.auth import get_user_model
from django.db import IntegrityError, models, transaction


class SetupAlreadyCompleted(Exception):
    """Raised when attempting to complete first-run setup more than once."""


class HouseholdSetup(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    completed_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"HouseholdSetup(completed_at={self.completed_at.isoformat()})"


def is_setup_complete():
    return (
        HouseholdSetup.objects.filter(pk=1).exists()
        or get_user_model().objects.exists()
    )


def complete_initial_setup(*, username, password, email=""):
    User = get_user_model()
    with transaction.atomic():
        if User.objects.exists():
            raise SetupAlreadyCompleted("Household setup has already been completed.")
        try:
            HouseholdSetup.objects.create(pk=1)
        except IntegrityError as exc:
            raise SetupAlreadyCompleted(
                "Household setup has already been completed."
            ) from exc
        return User.objects.create_superuser(
            username=username,
            email=email,
            password=password,
        )
