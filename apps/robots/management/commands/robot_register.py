"""Register a physical robot (driven through robot_bridge/) and print its API key once.

    python manage.py robot_register --code go2 --name "Робособака Go2" --model "Unitree Go2"
    python manage.py robot_register --code go2 --new-key      # issue a new key, old one stops working
"""

from django.core.management.base import BaseCommand, CommandError

from apps.campus.models import Zone
from apps.core.audit import log_action
from apps.robots.models import Robot


class Command(BaseCommand):
    help = "Register a physical robot for the bridge and print its API key."

    def add_arguments(self, parser):
        parser.add_argument("--code", required=True, help="Short code, e.g. go2")
        parser.add_argument("--name", default="", help="Display name")
        parser.add_argument("--model", default="", help="Model, e.g. Unitree Go2")
        parser.add_argument("--max-speed", type=float, default=None, help="Speed limit for manual control, m/s")
        parser.add_argument("--base-zone", type=int, default=None, help="Zone id of the robot's base")
        parser.add_argument("--no-camera", action="store_true")
        parser.add_argument("--no-speaker", action="store_true")
        parser.add_argument("--new-key", action="store_true", help="Issue a new key for an existing robot")

    def handle(self, *args, **opts):
        robot, created = Robot.objects.get_or_create(
            code=opts["code"], defaults={"name": opts["name"] or opts["code"], "is_simulated": False}
        )
        if not created and robot.is_simulated:
            raise CommandError(f"Robot {robot.code} is a simulator. Pick another --code for the physical robot.")
        changed = []
        for field, value in (("name", opts["name"]), ("model_name", opts["model"])):
            if value:
                setattr(robot, field, value)
                changed.append(field)
        if opts["max_speed"] is not None:
            if not 0.05 <= opts["max_speed"] <= 2.0:
                raise CommandError("--max-speed must be between 0.05 and 2.0 m/s")
            robot.max_speed = opts["max_speed"]
            changed.append("max_speed")
        if opts["base_zone"] is not None:
            robot.base_zone = Zone.objects.filter(pk=opts["base_zone"]).first()
            if robot.base_zone is None:
                raise CommandError("Zone not found")
            changed.append("base_zone")
        if opts["no_camera"]:
            robot.has_camera = False
            changed.append("has_camera")
        if opts["no_speaker"]:
            robot.has_speaker = False
            changed.append("has_speaker")
        key = None
        if created or opts["new_key"] or not robot.key_id:
            key = robot.issue_key()
            changed += ["key_id", "key_hash"]
        robot.save()
        if key:
            log_action("robot.key_issued", target=f"robot:{robot.pk}")
        self.stdout.write(self.style.SUCCESS(f"{'Создан' if created else 'Обновлён'} робот «{robot.name}» (код {robot.code}, id {robot.pk})."))
        if key:
            self.stdout.write("Ключ для моста (показывается один раз):")
            self.stdout.write(f"  QORGAU_ROBOT_KEY={key}")
        else:
            self.stdout.write("Ключ не менялся. Новый ключ: --new-key")
