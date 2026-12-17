import time

from django.core.management.base import BaseCommand

from inventory.cloud_backup import run_auto_backup_cycle, upload_backup_to_cloud_storage
from inventory.sync import sync_with_remote


class Command(BaseCommand):
    help = 'Automatically synchronize with the online server and/or back up to cloud storage when internet is available.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--remote-url',
            dest='remote_url',
            default=None,
            help='Override SYNC_REMOTE_URL from settings/.env.',
        )
        parser.add_argument(
            '--token',
            dest='token',
            default=None,
            help='Override SYNC_API_TOKEN from settings/.env.',
        )
        parser.add_argument(
            '--watch',
            action='store_true',
            help='Run continuously and sync/back up periodically whenever internet is available.',
        )
        parser.add_argument(
            '--interval',
            type=int,
            default=60,
            help='Seconds between checks in --watch mode (default: 60).',
        )

    def handle(self, *args, **options):
        remote_url = options['remote_url']
        token = options['token']
        watch = options['watch']
        interval = max(10, int(options['interval']))

        while True:
            if remote_url or token:
                result = sync_with_remote(remote_url=remote_url, token=token)
                self._print_result('SYNC', result)
                if not watch:
                    cloud_res = upload_backup_to_cloud_storage(force=True)
                    if cloud_res.get('configured'):
                        self._print_result('CLOUD BACKUP', cloud_res)
            else:
                results = run_auto_backup_cycle(force=not watch)
                if not results:
                    if not watch:
                        self.stdout.write(
                            self.style.WARNING('No remote sync or cloud storage configured yet; skipping.')
                        )
                else:
                    if 'server_sync' in results:
                        self._print_result('SYNC', results['server_sync'])
                    if 'cloud_storage' in results:
                        self._print_result('CLOUD BACKUP', results['cloud_storage'])

            if not watch:
                break
            time.sleep(interval)

    def _print_result(self, label, result):
        if result.get('ok'):
            self.stdout.write(self.style.SUCCESS(f"[{label} OK] {result['message']}"))
        elif result.get('status') == 'OFFLINE':
            self.stdout.write(self.style.WARNING(f"[{label} OFFLINE] {result['message']}"))
        else:
            self.stdout.write(self.style.ERROR(f"[{label} ERROR] {result['message']}"))
