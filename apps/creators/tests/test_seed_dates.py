"""Demo events fall on the days that their names say."""

from datetime import date, time, timedelta
from unittest import mock

from django.test import SimpleTestCase
from django.utils import timezone

from apps.creators.management.commands.seed_data import FRIDAY, THURSDAY, _first_friday, _on


class SeedDateTest(SimpleTestCase):
    def test_every_day_of_the_year(self):
        for offset in range(366):
            today = date(2027, 1, 1) + timedelta(days=offset)
            with self.subTest(today=today), mock.patch.object(timezone, "localdate", return_value=today):
                open_mic = timezone.localtime(_on(THURSDAY, time(19), 2))
                self.assertEqual((open_mic.weekday(), open_mic.hour), (THURSDAY, 19))
                self.assertIn((open_mic.date() - today).days, range(2, 9))
                art_walk = timezone.localtime(_first_friday(time(17), 14))
                self.assertEqual((art_walk.weekday(), art_walk.hour), (FRIDAY, 17))
                self.assertLessEqual(art_walk.day, 7)
                self.assertGreaterEqual((art_walk.date() - today).days, 14)
