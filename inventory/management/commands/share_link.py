import time

from django.core.management.base import BaseCommand

from inventory.tunnel import get_active_tunnel, start_tunnel, stop_tunnel


class Command(BaseCommand):
    help = 'Start a zero-deploy public HTTPS share link for installing the app on laptops & phones.'

    def add_arguments(self, parser):
        parser.add_argument('--port', type=int, default=8000, help='Local server port (default: 8000)')
        parser.add_argument('--stop', action='store_true', help='Stop any running share tunnel')
        parser.add_argument('--wait', action='store_true', help='Keep running until Ctrl+C')

    def handle(self, *args, **options):
        if options['stop']:
            stopped = stop_tunnel()
            msg = 'Share tunnel stopped.' if stopped else 'No active share tunnel was running.'
            self.stdout.write(msg)
            return

        res = start_tunnel(port=options['port'])
        if not res['ok']:
            self.stderr.write(self.style.ERROR(res['message']))
            return

        url = res['url']
        self.stdout.write(self.style.SUCCESS(f"Public Install Link : {url}/install/"))
        self.stdout.write(self.style.SUCCESS(f"Public App Link     : {url}/"))

        if options['wait']:
            try:
                while get_active_tunnel().get('active'):
                    time.sleep(2)
            except KeyboardInterrupt:
                stop_tunnel()
                self.stdout.write('\nShare tunnel stopped.')
