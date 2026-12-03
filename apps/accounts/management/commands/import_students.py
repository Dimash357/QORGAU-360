"""Create student accounts from the university list.

    python manage.py import_students students.csv

CSV in UTF-8 with the header: student_id,last_name,first_name,password
Names of existing students are updated from the list; their passwords are not changed.
"""

import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role, User

COLUMNS = {"student_id", "last_name", "first_name", "password"}


class Command(BaseCommand):
    help = "Create or update student accounts from a CSV file."

    def add_arguments(self, parser):
        parser.add_argument("path")

    @transaction.atomic
    def handle(self, *args, path, **options):
        created = updated = 0
        with open(path, newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            if not COLUMNS <= set(reader.fieldnames or []):
                raise CommandError("CSV header must contain: " + ", ".join(sorted(COLUMNS)))
            for line, row in enumerate(reader, start=2):
                data = {key: (row[key] or "").strip() for key in COLUMNS}
                if not data["student_id"] or not data["last_name"]:
                    raise CommandError(f"Line {line}: student_id and last_name are required.")
                user = User.objects.filter(username=data["student_id"]).first()
                if user is None:
                    if not data["password"]:
                        raise CommandError(f"Line {line}: password is required for a new student.")
                    user = User(username=data["student_id"], role=Role.STUDENT)
                    user.set_password(data["password"])
                    created += 1
                elif user.role != Role.STUDENT:
                    raise CommandError(f"Line {line}: {user.username} is a staff account.")
                else:
                    updated += 1
                user.last_name, user.first_name = data["last_name"], data["first_name"]
                user.save()
        self.stdout.write(self.style.SUCCESS(f"Created: {created}, updated: {updated}."))
