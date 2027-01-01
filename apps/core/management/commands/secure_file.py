"""
Take an uploaded file off the public site, but keep it as evidence.

    python manage.py secure_file https://hub.example/media/creators/media/a.jpg
"""

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from apps.core.legal_holds import PRIVATE_FOLDER, file_name_from, secure_file


class Command(BaseCommand):
    help = "Move an uploaded file to private storage, to keep it as evidence"

    def add_arguments(self, parser):
        parser.add_argument("address", help="The file's address on the site")

    def handle(self, *args, address, **options):
        name = file_name_from(address)
        try:
            found = bool(name) and default_storage.exists(name)
        except SuspiciousFileOperation:
            found = False
        if not found:
            raise CommandError("No uploaded file has that address.")
        if default_storage.generate_filename(name).startswith(PRIVATE_FOLDER):
            raise CommandError("That file is already private.")
        try:
            kept_as, digest = secure_file(name)
        except OSError as error:
            raise CommandError(f"The file wasn't moved: {error}") from error
        self.stdout.write(self.style.SUCCESS(f"Moved to private storage as {kept_as}"))
        self.stdout.write(f"SHA-256: {digest}")
        self.stdout.write(
            "Check that its old address no longer works. If you have a CDN, clear its copy. "
            "Backups made before now still contain it."
        )
