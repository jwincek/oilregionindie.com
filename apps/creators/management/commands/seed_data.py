"""
Seed the database with initial data.

Usage:
    python manage.py seed_data           # Taxonomy only (safe to re-run)
    python manage.py seed_data --pages   # Taxonomy + Wagtail pages (soft launch)
    python manage.py seed_data --full    # Taxonomy + sample content + pages (dev/demo)
"""

from datetime import datetime, time, timedelta
from time import sleep as sleep_seconds

from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.geocoding import geocode_address
from apps.core.models import Address, AvailabilityType, ProfileAvailability, SocialPlatform
from apps.creators.models import (
    CreatorMembership,
    CreatorProfile,
    CreatorSocialLink,
    Discipline,
    Genre,
    MediaItem,
    Skill,
)
from apps.events.models import BookingRequest, Event, EventSlot
from apps.venues.models import Amenity, VenueArea, VenueContact, VenueProfile

User = get_user_model()

THURSDAY, FRIDAY, SATURDAY = 3, 4, 5


def _on(weekday, at, earliest):
    """The first such weekday at least `earliest` days from today (or ago, if negative)."""
    day = timezone.localdate() + timedelta(days=earliest)
    day += timedelta(days=(weekday - day.weekday()) % 7)
    return timezone.make_aware(datetime.combine(day, at))


def _first_friday(at, earliest):
    """The first Friday of a month, at least `earliest` days from today."""
    start = _on(FRIDAY, at, earliest)
    while timezone.localtime(start).day > 7:
        earliest += 7
        start = _on(FRIDAY, at, earliest)
    return start


# =========================================================================
# TAXONOMY DATA (safe to re-run)
# =========================================================================

# (discipline_name, icon, [skills])
DISCIPLINES_WITH_SKILLS = [
    ("Musician", "music", [
        "Acoustic Guitar", "Electric Guitar", "Classical Guitar",
        "Bass Guitar", "Upright Bass", "Vocals", "Drums", "Percussion",
        "Piano", "Keys/Synthesizer", "Violin/Fiddle", "Mandolin",
        "Banjo", "Ukulele", "Lap Steel", "Dobro", "Harmonica",
        "Saxophone", "Trumpet", "Trombone", "Flute", "Cello",
        "DJ/Turntables", "Electronic Production", "Sound Engineering", "Songwriting",
    ]),
    ("Visual Artist", "palette", [
        "Oil Painting", "Acrylic Painting", "Watercolor", "Drawing",
        "Charcoal", "Pastel", "Digital Illustration", "Screen Printing",
        "Printmaking", "Collage", "Murals", "Graphic Design",
        "Calligraphy", "Portraiture", "Landscape", "Abstract",
    ]),
    ("Jeweler", "gem", [
        "Silversmithing", "Goldsmithing", "Beadwork", "Wire Wrapping",
        "Lapidary", "Metal Casting", "Metalwork", "Enameling",
        "Stone Setting", "Engraving", "Resin",
    ]),
    ("Ceramicist", "coffee", [
        "Wheel Throwing", "Hand Building", "Slab Building", "Coiling",
        "Glazing", "Raku", "Pit Firing", "Sculpture", "Tile Making",
    ]),
    ("Photographer", "camera", [
        "Portrait", "Landscape", "Street Photography", "Concert/Live Music",
        "Documentary", "Fine Art", "Film/Analog", "Digital",
        "Darkroom Printing", "Photo Editing",
    ]),
    ("Sculptor", "box", [
        "Stone Carving", "Wood Carving", "Metal Sculpture", "Welding",
        "Bronze Casting", "Clay/Ceramic Sculpture", "Found Object/Assemblage",
        "Installation", "Kinetic Sculpture",
    ]),
    ("Printmaker", "printer", [
        "Letterpress", "Linocut", "Woodcut", "Etching",
        "Lithography", "Screen Printing", "Monotype", "Risograph",
    ]),
    ("Textile Artist", "scissors", [
        "Weaving", "Knitting", "Crochet", "Embroidery", "Quilting",
        "Dyeing", "Felting", "Sewing/Garment Making", "Macrame", "Tapestry",
    ]),
    ("Woodworker", "hammer", [
        "Furniture Making", "Cabinetry", "Turning/Lathe", "Carving",
        "Joinery", "Scroll Saw", "Pyrography", "Instrument Building",
    ]),
    ("Glassblower", "droplet", [
        "Blown Glass", "Lampwork", "Fused Glass", "Stained Glass",
        "Glass Casting", "Glass Etching",
    ]),
    ("Leather Worker", "briefcase", [
        "Tooling", "Saddle Making", "Bag Making", "Wallet/Small Goods",
        "Belts", "Dyeing/Finishing", "Carving",
    ]),
    ("Mixed Media", "layers", [
        "Assemblage", "Collage", "Installation", "Book Arts",
        "Zine Making", "Art Journaling", "Encaustic",
    ]),
]

GENRES = [
    "Indie Rock", "Folk", "Americana", "Blues", "Jazz", "Electronic",
    "Hip Hop", "Punk", "Singer-Songwriter", "Bluegrass", "Country",
    "Metal", "Alternative", "Experimental", "R&B/Soul", "Acoustic",
    "Psychedelic", "Post-Rock", "Noise", "Ambient",
]

AMENITIES = [
    "PA System", "Stage", "Lighting Rig", "Green Room", "Backline Available",
    "Parking", "Street Parking", "Accessible", "All Ages", "21+",
    "Kitchen", "Full Bar", "Beer/Wine Only", "Outdoor Space", "Patio",
    "Wi-Fi", "Projector/Screen", "Gallery Walls", "Display Cases",
    "Loading Dock", "Air Conditioning", "Seating", "Standing Room",
]

# (name, applies_to, description, sort_order)
AVAILABILITY_TYPES = [
    ("Available for Booking", "creator", "Open to live performance opportunities", 1),
    ("Open to Collaboration", "creator", "Interested in working with other creators", 2),
    ("Accepting Commissions", "creator", "Taking custom orders for artwork, jewelry, etc.", 3),
    ("Available for Hire", "creator", "Session work, photography, design, etc.", 4),
    ("Seeking Members", "creator", "Band or collective looking for new members", 5),
    ("Accepting Booking Requests", "venue", "Open to booking inquiries from creators", 1),
    ("Gallery Space Available", "venue", "Wall space or display area for visual artists", 2),
    ("Seeking Acts", "venue", "Actively looking for performers to fill dates", 3),
    ("Open for Private Events", "venue", "Available for private bookings and rentals", 4),
]


class Command(BaseCommand):
    help = "Seed the database with taxonomy data and optionally sample content"

    def add_arguments(self, parser):
        parser.add_argument(
            "--pages",
            action="store_true",
            help="Also create Wagtail pages (home, about, blog) for soft launch",
        )
        parser.add_argument(
            "--full",
            action="store_true",
            help="Also create sample creators, venues, events, and Wagtail pages (fresh DB only)",
        )

    def handle(self, *args, **options):
        self._seed_taxonomy()

        if options["full"]:
            self._seed_sample_content()
            self._seed_wagtail_pages()
        elif options["pages"]:
            self._seed_wagtail_pages()

    # =====================================================================
    # TAXONOMY (idempotent, safe to re-run)
    # =====================================================================

    def _seed_taxonomy(self):
        total_skills = 0

        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding disciplines and skills..."))
        for disc_name, icon, skill_names in DISCIPLINES_WITH_SKILLS:
            disc, created = Discipline.objects.get_or_create(
                name=disc_name, defaults={"icon": icon},
            )
            status = "+" if created else "="
            self.stdout.write(f"  [{status}] {disc_name}")

            for skill_name in skill_names:
                skill, sk_created = Skill.objects.get_or_create(
                    name=skill_name, discipline=disc,
                )
                if sk_created:
                    total_skills += 1

        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding genres..."))
        for name in GENRES:
            Genre.objects.get_or_create(name=name)

        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding amenities..."))
        for name in AMENITIES:
            Amenity.objects.get_or_create(name=name)

        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding availability types..."))
        for name, applies_to, description, sort_order in AVAILABILITY_TYPES:
            AvailabilityType.objects.get_or_create(
                name=name,
                defaults={
                    "applies_to": applies_to,
                    "description": description,
                    "sort_order": sort_order,
                },
            )

        self.stdout.write(self.style.SUCCESS(
            f"\nTaxonomy: {len(DISCIPLINES_WITH_SKILLS)} disciplines, "
            f"{total_skills} new skills, {len(GENRES)} genres, "
            f"{len(AMENITIES)} amenities, {len(AVAILABILITY_TYPES)} availability types."
        ))

    # =====================================================================
    # SAMPLE CONTENT (run once on fresh DB)
    # =====================================================================

    def _seed_sample_content(self):
        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding sample content..."))

        if CreatorProfile.objects.exists():
            self.stdout.write(self.style.WARNING(
                "  Creators already exist — skipping sample content. "
                "Use --full only on a fresh database."
            ))
            return

        # --- Helper to get skill by name ---
        def skill(name):
            return Skill.objects.get(name=name)

        def disc(name):
            return Discipline.objects.get(name=name)

        def genre(name):
            return Genre.objects.get(name=name)

        def amenity(name):
            return Amenity.objects.get(name=name)

        # Sample people and links are made up. Link only to example.com, which
        # is reserved: a name on a real site may belong to somebody.

        # --- Sample users (password: "testpass123" for all) ---
        self.stdout.write("  Creating sample users...")
        users = {}
        for username in [
            "alice", "bob", "carol", "dave", "eve",
            "frank", "grace", "venue_belize", "venue_midtown", "venue_petrol",
        ]:
            u = User.objects.create_user(
                username=username,
                email=f"{username}@oilregion-demo.example",
                password="testpass123",
            )
            users[username] = u

        # =================================================================
        # CREATORS
        # =================================================================
        self.stdout.write("  Creating sample creators...")

        # Alice — solo musician, guitar + vocals
        alice = CreatorProfile.objects.create(
            user=users["alice"],
            display_name="Alice Brewster",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Singer-songwriter from Oil City. Acoustic folk with Appalachian roots.</p>",
            location="Pittsburgh, PA",
            home_region="Oil City, PA",
            publish_status="published",
        )
        alice.skills.add(skill("Acoustic Guitar"), skill("Vocals"), skill("Songwriting"))
        alice.genres.add(genre("Folk"), genre("Singer-Songwriter"), genre("Americana"))
        alice.sync_disciplines_from_skills()
        CreatorSocialLink.objects.create(
            creator=alice, platform=SocialPlatform.BANDCAMP,
            url="https://example.com/alice-brewster",
        )

        # Bob — visual artist + jeweler (the cross-discipline case)
        bob = CreatorProfile.objects.create(
            user=users["bob"],
            display_name="Bob Hartman",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Oil painter and silversmith based in Franklin. Inspired by the Allegheny landscape.</p>",
            location="Franklin, PA",
            home_region="Venango County, PA",
            publish_status="published",
        )
        bob.skills.add(
            skill("Oil Painting"), skill("Watercolor"),
            skill("Silversmithing"), skill("Stone Setting"),
        )
        bob.genres.add()
        bob.sync_disciplines_from_skills()
        CreatorSocialLink.objects.create(
            creator=bob, platform=SocialPlatform.INSTAGRAM,
            url="https://example.com/bob-hartman",
        )
        CreatorSocialLink.objects.create(
            creator=bob, platform=SocialPlatform.ETSY,
            url="https://example.com/bob-hartman-shop",
        )

        # Carol — photographer
        carol = CreatorProfile.objects.create(
            user=users["carol"],
            display_name="Carol Sears",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Documentary photographer. Capturing the stories of small-town Pennsylvania.</p>",
            location="Titusville, PA",
            home_region="Titusville, PA",
            publish_status="published",
        )
        carol.skills.add(
            skill("Documentary"), skill("Concert/Live Music"), skill("Film/Analog"),
        )
        carol.sync_disciplines_from_skills()

        # Dave — ceramicist
        dave = CreatorProfile.objects.create(
            user=users["dave"],
            display_name="Dave Oakman",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Functional pottery and raku firing. Studio in Cranberry.</p>",
            location="Cranberry, PA",
            home_region="Venango County, PA",
            publish_status="published",
        )
        dave.skills.add(skill("Wheel Throwing"), skill("Raku"), skill("Glazing"))
        dave.sync_disciplines_from_skills()

        # Eve — multi-instrumentalist, unpublished (for testing)
        eve = CreatorProfile.objects.create(
            user=users["eve"],
            display_name="Eve Lanich",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Work in progress.</p>",
            location="Oil City, PA",
            home_region="Oil City, PA",
            publish_status="draft",
        )
        eve.skills.add(skill("Piano"), skill("Vocals"))
        eve.sync_disciplines_from_skills()

        # Frank — musician (bass, guitar)
        frank = CreatorProfile.objects.create(
            user=users["frank"],
            display_name="Frank Custer",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Bass player. Plays in everything from punk to bluegrass.</p>",
            location="Oil City, PA",
            home_region="Oil City, PA",
            publish_status="published",
        )
        frank.skills.add(
            skill("Bass Guitar"), skill("Upright Bass"),
            skill("Electric Guitar"), skill("Vocals"),
        )
        frank.genres.add(genre("Punk"), genre("Bluegrass"), genre("Indie Rock"))
        frank.sync_disciplines_from_skills()

        # Grace — textile artist + mixed media
        grace = CreatorProfile.objects.create(
            user=users["grace"],
            display_name="Grace Huegel",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
            bio="<p>Fiber art and mixed media. Quilts, weavings, and zines.</p>",
            location="Meadville, PA",
            home_region="Oil City, PA",
            publish_status="published",
        )
        grace.skills.add(
            skill("Weaving"), skill("Quilting"), skill("Zine Making"),
        )
        grace.sync_disciplines_from_skills()

        # --- Band: The Demo Derricks (made up) ---
        band_user = User.objects.create_user(
            username="demo_derricks",
            email="derricks@oilregion-demo.example",
            password="testpass123",
        )
        band = CreatorProfile.objects.create(
            user=band_user,
            display_name="The Demo Derricks",
            profile_type=CreatorProfile.ProfileType.BAND,
            bio="<p>A made-up indie rock band, here to show what a band's page looks like.</p>",
            location="Oil City, PA",
            home_region="Venango County, PA",
            publish_status="published",
        )
        band.managers.add(users["alice"], users["frank"])
        band.skills.add(
            skill("Electric Guitar"), skill("Bass Guitar"),
            skill("Drums"), skill("Vocals"),
        )
        band.genres.add(genre("Indie Rock"), genre("Alternative"), genre("Punk"))
        band.sync_disciplines_from_skills()
        CreatorSocialLink.objects.create(
            creator=band, platform=SocialPlatform.BANDCAMP,
            url="https://example.com/the-demo-derricks",
        )

        # Memberships
        CreatorMembership.objects.create(
            group=band, member=alice, role="Guitar, Vocals", sort_order=1,
        )
        CreatorMembership.objects.create(
            group=band, member=frank, role="Bass", sort_order=2,
        )

        # --- Collective: The Demo Makers Collective (made up) ---
        collective_user = User.objects.create_user(
            username="demo_makers",
            email="makers@oilregion-demo.example",
            password="testpass123",
        )
        collective = CreatorProfile.objects.create(
            user=collective_user,
            display_name="The Demo Makers Collective",
            profile_type=CreatorProfile.ProfileType.COLLECTIVE,
            bio="<p>A made-up group of artists and makers, here to show what a collective's page looks like.</p>",
            location="Oil City, PA",
            home_region="Venango County, PA",
            publish_status="published",
        )
        collective.managers.add(users["bob"], users["grace"])
        CreatorMembership.objects.create(group=collective, member=bob, role="Visual Art", sort_order=1)
        CreatorMembership.objects.create(group=collective, member=grace, role="Fiber Art", sort_order=2)
        CreatorMembership.objects.create(group=collective, member=carol, role="Photography", sort_order=3)
        CreatorMembership.objects.create(group=collective, member=dave, role="Ceramics", sort_order=4)

        # --- Media items ---
        MediaItem.objects.create(
            creator=alice, title="Reckoning (Live at Mid-Town)",
            media_type=MediaItem.MediaType.AUDIO,
            description="Sample entry with no recording. A real one would have a player here.",
            is_featured=True, sort_order=1,
        )
        MediaItem.objects.create(
            creator=alice, title="Upstream",
            media_type=MediaItem.MediaType.AUDIO,
            description="Sample entry with no recording.",
            sort_order=2,
        )
        MediaItem.objects.create(
            creator=bob, title="Allegheny Morning (Oil on Canvas)",
            media_type=MediaItem.MediaType.IMAGE,
            description="36x48, oil on stretched canvas. Inspired by the view from Petroleum Centre.",
            is_featured=True, sort_order=1,
        )
        MediaItem.objects.create(
            creator=band, title="Full Set at Petrol Alley",
            media_type=MediaItem.MediaType.EMBED,
            description="Sample entry with no video. A real one would have a player here.",
            is_featured=True, sort_order=1,
        )

        self.stdout.write(f"  Created {CreatorProfile.objects.count()} creator profiles")
        self.stdout.write(f"  Created {CreatorMembership.objects.count()} memberships")

        # =================================================================
        # VENUES
        # =================================================================
        self.stdout.write("  Creating sample venues...")

        belize_addr = Address.objects.create(
            street="210 Seneca St", city="Oil City", state="PA", zip_code="16301",
        )
        belize = VenueProfile.objects.create(
            user=users["venue_belize"],
            name="Belize's",
            venue_type=VenueProfile.VenueType.BAR,
            description="<p>Dive bar with live music. The heart of Oil City's North Side music scene since the 90s.</p>",
            address=belize_addr, city="Oil City", state="PA",
            capacity=75, publish_status="published",
        )
        belize.amenities.add(amenity("PA System"), amenity("Stage"), amenity("Full Bar"), amenity("21+"))
        VenueArea.objects.create(venue=belize, name="Main Room", capacity=75, sort_order=1)
        VenueArea.objects.create(venue=belize, name="Back Patio", capacity=30, sort_order=2)
        VenueContact.objects.create(
            venue=belize, contact_type=VenueContact.ContactType.BOOKING,
            method=VenueContact.Method.EMAIL, value="booking@belizes-oilcity.example",
            name="Mike", notes="Email preferred. Best response on weekdays.",
        )
        VenueContact.objects.create(
            venue=belize, contact_type=VenueContact.ContactType.BOOKING,
            method=VenueContact.Method.PHONE, value="814-555-0101",
            name="Mike", notes="Call after 2pm.",
        )

        midtown_addr = Address.objects.create(
            street="218 Seneca St", city="Oil City", state="PA", zip_code="16301",
        )
        midtown = VenueProfile.objects.create(
            user=users["venue_midtown"],
            name="Mid-Town Cafe",
            venue_type=VenueProfile.VenueType.CAFE,
            description="<p>Coffee shop and community gathering space. Acoustic shows, open mics, and art on the walls.</p>",
            address=midtown_addr, city="Oil City", state="PA",
            capacity=40, publish_status="published",
        )
        midtown.amenities.add(
            amenity("PA System"), amenity("All Ages"), amenity("Wi-Fi"),
            amenity("Gallery Walls"), amenity("Seating"),
        )
        VenueArea.objects.create(venue=midtown, name="Performance Corner", capacity=40, sort_order=1)
        VenueContact.objects.create(
            venue=midtown, contact_type=VenueContact.ContactType.BOOKING,
            method=VenueContact.Method.EMAIL, value="music@midtowncafe.example",
        )
        VenueContact.objects.create(
            venue=midtown, contact_type=VenueContact.ContactType.GENERAL,
            method=VenueContact.Method.EMAIL, value="hello@midtowncafe.example",
        )

        # Plain street text, not "Seneca St (outdoor)" — the parenthetical
        # isn't a real address and geocodes to nothing; the outdoor nature
        # is already conveyed by venue_type and the description below.
        petrol_addr = Address.objects.create(
            street="Seneca St", city="Oil City", state="PA", zip_code="16301",
        )
        petrol = VenueProfile.objects.create(
            user=users["venue_petrol"],
            name="Petrol Alley",
            venue_type=VenueProfile.VenueType.OUTDOOR,
            description="<p>Outdoor performance space next to the National Transit Building. Home of the summer concert series.</p>",
            address=petrol_addr, city="Oil City", state="PA",
            capacity=150, publish_status="published",
        )
        petrol.amenities.add(
            amenity("PA System"), amenity("Stage"), amenity("All Ages"),
            amenity("Outdoor Space"), amenity("Accessible"),
        )
        VenueArea.objects.create(venue=petrol, name="Main Stage", capacity=150, sort_order=1)
        VenueContact.objects.create(
            venue=petrol, contact_type=VenueContact.ContactType.BOOKING,
            method=VenueContact.Method.EMAIL, value="events@petrol-alley.example",
        )

        self.stdout.write(f"  Created {VenueProfile.objects.count()} venues")

        # Real geocoding, not fixture coordinates — hand-typed lat/long
        # here previously described a made-up "downtown Oil City" point
        # that didn't actually correspond to these streets. Requires
        # network access to Nominatim; addresses are left un-geocoded
        # (and picked up later by geocode_addresses / the daily task)
        # if it's unreachable.
        self.stdout.write("  Geocoding sample venue addresses...")
        for addr in (belize_addr, midtown_addr, petrol_addr):
            if not geocode_address(addr):
                self.stdout.write(self.style.WARNING(
                    f"    Could not geocode {addr.full_display} — "
                    "run `manage.py geocode_addresses` later."
                ))
            sleep_seconds(1.1)  # Nominatim rate limit

        # =================================================================
        # EVENTS
        # =================================================================
        self.stdout.write("  Creating sample events...")

        # Upcoming: Friday Night at Belize's
        friday_show = Event.objects.create(
            created_by=users["venue_belize"],
            title="Friday Night at Belize's",
            event_type=Event.EventType.CONCERT,
            venue=belize,
            organizing_venue=belize,
            start_datetime=_on(FRIDAY, time(20, 30), 7),
            doors_time=time(20, 0),
            is_free=False,
            ticket_price_cents=500,
            ages=Event.Ages.DRINKING_AGE,
            is_published=True,
        )
        belize_main = belize.areas.get(name="Main Room")
        EventSlot.objects.create(
            event=friday_show, creator=alice,
            start_time=time(20, 30), end_time=time(21, 15),
            venue_area=belize_main, set_description="Acoustic Set",
            sort_order=1, status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=friday_show, creator=band,
            start_time=time(21, 30), end_time=time(23, 0),
            venue_area=belize_main, set_description="Full Band",
            sort_order=2, status=EventSlot.Status.CONFIRMED,
        )

        # Upcoming: Open Mic at Mid-Town
        open_mic = Event.objects.create(
            created_by=users["venue_midtown"],
            title="Thursday Open Mic",
            event_type=Event.EventType.OPEN_MIC,
            venue=midtown,
            organizing_venue=midtown,
            start_datetime=_on(THURSDAY, time(19, 0), 2),
            doors_time=time(18, 30),
            is_free=True,
            ages=Event.Ages.ALL,
            is_published=True,
        )

        # Upcoming: Art Walk (multi-venue, organized by collective)
        art_walk = Event.objects.create(
            created_by=collective_user,
            title="First Friday Art Walk",
            event_type=Event.EventType.ART_SHOW,
            venue=None,  # multi-venue, no single host
            organizing_creator=collective,
            start_datetime=_first_friday(time(17, 0), 14),
            is_free=True,
            is_published=True,
            description="<p>Gallery openings, live demos, and music across downtown Oil City.</p>",
        )
        EventSlot.objects.create(
            event=art_walk, creator=bob,
            set_description="Live painting demo",
            sort_order=1, status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=art_walk, creator=grace,
            set_description="Weaving demonstration",
            sort_order=2, status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=art_walk, creator=carol,
            set_description="Photo exhibition",
            sort_order=3, status=EventSlot.Status.CONFIRMED,
        )

        # Past: Last Month's Show
        past_show = Event.objects.create(
            created_by=users["venue_petrol"],
            title="Saturday Night at Petrol Alley",
            event_type=Event.EventType.CONCERT,
            venue=petrol,
            organizing_venue=petrol,
            start_datetime=_on(SATURDAY, time(18, 0), -35),
            is_free=True,
            is_published=True,
        )
        petrol_stage = petrol.areas.get(name="Main Stage")
        EventSlot.objects.create(
            event=past_show, creator=alice,
            start_time=time(18, 0), end_time=time(19, 0),
            venue_area=petrol_stage,
            sort_order=1, status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=past_show, creator=band,
            start_time=time(19, 30), end_time=time(21, 0),
            venue_area=petrol_stage,
            sort_order=2, status=EventSlot.Status.CONFIRMED,
        )

        # Past: Maker Market
        past_market = Event.objects.create(
            created_by=collective_user,
            title="Mid-Town Maker Market",
            event_type=Event.EventType.MARKET,
            venue=midtown,
            organizing_creator=collective,
            organizing_venue=midtown,
            start_datetime=_on(SATURDAY, time(10, 0), -90),
            is_free=True,
            is_published=True,
        )
        EventSlot.objects.create(
            event=past_market, creator=bob,
            set_description="Jewelry booth", sort_order=1,
            status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=past_market, creator=dave,
            set_description="Pottery booth", sort_order=2,
            status=EventSlot.Status.CONFIRMED,
        )
        EventSlot.objects.create(
            event=past_market, creator=grace,
            set_description="Fiber art & zines", sort_order=3,
            status=EventSlot.Status.CONFIRMED,
        )

        # --- Sample booking request ---
        BookingRequest.objects.create(
            creator=alice,
            venue=midtown,
            initiated_by=users["alice"],
            direction=BookingRequest.Direction.CREATOR_TO_VENUE,
            event_type=Event.EventType.CONCERT,
            preferred_dates="Any Saturday in August",
            message="Hi! I'd love to do a solo acoustic set at Mid-Town. I've played there during the festival before and it's a great room for my sound.",
            status=BookingRequest.Status.PENDING,
        )

        self.stdout.write(f"  Created {Event.objects.count()} events with {EventSlot.objects.count()} slots")
        self.stdout.write(f"  Created {BookingRequest.objects.count()} booking request")

        # Signing in needs a confirmed email, and nobody can open these inboxes.
        EmailAddress.objects.bulk_create(
            EmailAddress(user=user, email=user.email, verified=True, primary=True)
            for user in User.objects.filter(email__endswith="@oilregion-demo.example")
        )

        # =================================================================
        # AVAILABILITY FLAGS
        # =================================================================
        self.stdout.write("  Setting availability flags...")

        avail_booking = AvailabilityType.objects.get(slug="available-for-booking")
        avail_commissions = AvailabilityType.objects.get(slug="accepting-commissions")
        avail_collab = AvailabilityType.objects.get(slug="open-to-collaboration")
        avail_venue_booking = AvailabilityType.objects.get(slug="accepting-booking-requests")
        avail_gallery = AvailabilityType.objects.get(slug="gallery-space-available")
        avail_seeking = AvailabilityType.objects.get(slug="seeking-acts")

        # Creator availability
        ProfileAvailability.objects.create(
            creator=alice, availability_type=avail_booking,
            note="Weekends, July\u2013September",
        )
        ProfileAvailability.objects.create(
            creator=alice, availability_type=avail_collab,
        )
        ProfileAvailability.objects.create(
            creator=bob, availability_type=avail_commissions,
            note="2\u20133 week turnaround on custom pieces",
        )
        ProfileAvailability.objects.create(
            creator=frank, availability_type=avail_booking,
            note="Available as a sideman or with the band",
        )
        ProfileAvailability.objects.create(
            creator=band, availability_type=avail_booking,
            note="Regional shows only, within 2 hours of Oil City",
        )
        ProfileAvailability.objects.create(
            creator=grace, availability_type=avail_commissions,
            note="Custom quilts and weavings, 4\u20136 week lead time",
        )

        # Venue availability
        ProfileAvailability.objects.create(
            venue=belize, availability_type=avail_venue_booking,
        )
        ProfileAvailability.objects.create(
            venue=belize, availability_type=avail_seeking,
            note="Looking for acoustic acts for Wednesday residency",
        )
        ProfileAvailability.objects.create(
            venue=midtown, availability_type=avail_venue_booking,
        )
        ProfileAvailability.objects.create(
            venue=midtown, availability_type=avail_gallery,
            note="Rotating monthly exhibits \u2014 submit portfolio to music@midtowncafe.example",
        )
        ProfileAvailability.objects.create(
            venue=petrol, availability_type=avail_venue_booking,
            note="Summer season only (June\u2013September)",
        )

        self.stdout.write(f"  Created {ProfileAvailability.objects.count()} availability flags")

    # =====================================================================
    # WAGTAIL PAGES
    # =====================================================================

    def _seed_wagtail_pages(self):
        from wagtail.models import Page, Site
        from apps.pages.models import (
            BlogIndexPage, BlogPost, ContentPage, HomePage,
            HomePageFeaturedCreator, HomePageFeaturedVenue,
        )

        self.stdout.write(self.style.MIGRATE_HEADING("\nSeeding Wagtail pages..."))

        if HomePage.objects.exists():
            self.stdout.write(self.style.WARNING("  HomePage already exists — skipping."))
            return

        root = Page.objects.first()

        # Remove Wagtail's default "Welcome to your new Wagtail site!" page
        # which occupies the 'home' slug
        for default_page in Page.objects.filter(depth=2, slug="home"):
            if not isinstance(default_page.specific, HomePage):
                self.stdout.write(f"  Removing default Wagtail page: {default_page.title}")
                default_page.delete()

        # Rebuild treebeard path data after deletion
        Page.fix_tree()
        root.refresh_from_db()

        # --- Home Page ---
        home = HomePage(
            title="Oil Region Creative Hub",
            slug="home",
            subtitle="A home for independent musicians, visual artists, makers, venues, and fans.",
            hero_text=(
                "<p>Born from twelve years of the Oil Region Indie Music Festival in Oil City, Pennsylvania. "
                "Now a year-round platform connecting creators, venues, and community.</p>"
            ),
        )
        root.add_child(instance=home)
        home.save_revision().publish()

        # Featured creators (link to seeded profiles)
        for i, creator in enumerate(CreatorProfile.objects.filter(
            publish_status="published",
            profile_type=CreatorProfile.ProfileType.INDIVIDUAL,
        )[:3]):
            HomePageFeaturedCreator.objects.create(
                page=home, creator=creator,
                blurb=f"{creator.discipline_list} — {creator.location}",
                sort_order=i,
            )

        # Featured venues
        for i, venue in enumerate(VenueProfile.objects.filter(
            publish_status="published",
        )[:3]):
            HomePageFeaturedVenue.objects.create(
                page=home, venue=venue,
                blurb=f"{venue.get_venue_type_display()} — {venue.city}, {venue.state}",
                sort_order=i,
            )

        # --- About page ---
        about = ContentPage(
            title="About",
            slug="about",
            subtitle="The story behind the Oil Region Creative Hub.",
            body=[
                ("heading", "From Festival to Platform"),
                ("paragraph", (
                    "<p>The Oil Region Indie Music Festival ran for twelve years in Oil City, Pennsylvania, "
                    "bringing together independent musicians, visual artists, jewelers, makers, and fans "
                    "across nine venues in the North Side business district. Free to attend, community-organized, "
                    "and powered by the Oil City Arts Council and the Pennsylvania Council on the Arts.</p>"
                )),
                ("paragraph", (
                    "<p>After pausing in 2020, the festival is evolving into something new: a year-round "
                    "online community where creators share their work, venues list their shows, and fans "
                    "discover the independent arts scene of western Pennsylvania and beyond.</p>"
                )),
                ("heading", "Open Source"),
                ("paragraph", (
                    "<p>The Oil Region Creative Hub is open-source software, released under the AGPL-3.0 license. "
                    "Other independent arts communities can deploy their own instance with their own branding "
                    "and creator base. The code is available on GitHub.</p>"
                )),
            ],
        )
        home.add_child(instance=about)
        about.save_revision().publish()

        # --- Feedback page ---
        feedback = ContentPage(
            title="Feedback",
            slug="feedback",
            subtitle="Help us improve the Oil Region Creative Hub.",
            body=[
                ("paragraph", (
                    "<p>This platform is in active development. Your feedback helps us "
                    "prioritize what to build next and catch issues we've missed. Whether you've "
                    "found a bug, have an idea for a feature, or just want to share your "
                    "experience — we'd love to hear from you.</p>"
                )),
                ("heading", "Where to Reach Us"),
                ("paragraph", (
                    "<p>This platform is built in the open on GitHub — that's the best "
                    "place to talk to us:</p>"
                    "<ul>"
                    "<li><b><a href=\"https://github.com/jwincek/oilregionindie.com/issues\">GitHub Issues</a></b> — "
                    "bug reports and feature requests. Our templates walk you through "
                    "what to include.</li>"
                    "<li><b><a href=\"https://github.com/jwincek/oilregionindie.com/discussions\">GitHub Discussions</a></b> — "
                    "questions, ideas, and help running your own hub.</li>"
                    "<li><b>Email</b> — prefer not to use GitHub? Write to "
                    '<a href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a> '
                    "and we'll take it from there.</li>"
                    "</ul>"
                )),
                ("heading", "Report a Bug"),
                ("paragraph", (
                    "<p>Something not working right? Let us know:</p>"
                    "<ul>"
                    "<li><b>What happened</b> — describe what you saw</li>"
                    "<li><b>What you expected</b> — what should have happened instead</li>"
                    "<li><b>Steps to reproduce</b> — how can we see the same issue?</li>"
                    "<li><b>Browser &amp; device</b> — e.g., Chrome on iPhone, Firefox on Windows</li>"
                    "</ul>"
                )),
                ("heading", "Suggest a Feature"),
                ("paragraph", (
                    "<p>Have an idea that would make the platform more useful? Tell us:</p>"
                    "<ul>"
                    "<li><b>What you'd like</b> — describe the feature</li>"
                    "<li><b>Why it matters</b> — how would it help you or the community?</li>"
                    "</ul>"
                )),
                ("paragraph", (
                    "<p>This project is open source under the AGPL-3.0 license. "
                    "If you're a developer, designer, or just curious, "
                    '<a href="https://github.com/jwincek/oilregionindie.com">visit the repository</a> '
                    "to see the code, open issues, or contribute.</p>"
                )),
            ],
        )
        home.add_child(instance=feedback)
        feedback.save_revision().publish()

        # --- Terms of Service ---
        tos = ContentPage(
            title="Terms of Service",
            slug="terms",
            subtitle="",
            body=[
                ("paragraph", (
                    "<p>The Oil Region Creative Hub is run by [FILL IN: legal name of the person or company that runs "
                    'the hub], in Pennsylvania. In these terms, "we" and "us" mean that operator. By creating an '
                    "account, you agree to these terms. They are written in plain language to be understood, not to "
                    "obscure your rights.</p>"
                )),
                ("heading", "Your Account"),
                ("paragraph", (
                    "<p>You must provide a valid email address and accurate information when creating your account. You "
                    "are responsible for keeping your account secure and for what happens under it.</p>"
                    "<p>You must be at least 13 years old to create an account, and at least 18 to sell.</p>"
                    "<p>If you're 13 to 17, you need a parent's or guardian's permission to use the hub, and an adult "
                    "must handle your bookings.</p>"
                )),
                ("heading", "Your Content"),
                ("paragraph", (
                    "<p>You keep ownership of what you post: profile information, media, events, opportunities, community posts, "
                    "endorsements and messages. By posting, you give us a non-exclusive, royalty-free license to store, "
                    "resize and display it as part of running the hub, such as showing your profile in the directory or "
                    "your event in the calendar and the weekly email.</p>"
                    "<p>Only post what you have the right to share. That includes music, photos, artwork and flyers made "
                    "by other people, and photos of other people.</p>"
                    "<p>You can delete your content or your account at any time. The license ends when the content is "
                    'deleted. Our <a href="/privacy/">Privacy Policy</a> explains what is kept after that, and why.</p>'
                )),
                ("heading", "Acceptable Use"),
                ("paragraph", (
                    "<p>You agree not to:</p>"
                    "<ul>"
                    "<li>Post content that is illegal, harassing, threatening or discriminatory</li>"
                    "<li>Post sexual content involving anyone under 18, or intimate images of anyone without their "
                    "consent, including AI-made ones</li>"
                    "<li>Post sexually explicit content, or post work meant for adults without marking it Mature (see the <a "
                    "href=\"/code-of-conduct/\">Code of Conduct</a>)</li>"
                    "<li>Say you're 18 or older to see mature work if you aren't</li>"
                    "<li>Post other people's private information without their permission</li>"
                    "<li>Impersonate another person or misrepresent your identity</li>"
                    "<li>Use the platform to spam, scam or mislead other people</li>"
                    "<li>Try to access other people's accounts or private data</li>"
                    "<li>Use automated tools to scrape content or create accounts</li>"
                    "</ul>"
                    "<p>We report apparent child sexual abuse material to the National Center for Missing and Exploited "
                    "Children, as the law requires.</p>"
                )),
                ("heading", "Intimate Images"),
                ("paragraph", (
                    "<p>If an intimate image or video of you is on the hub without your consent, use the <a "
                    "href=\"/removal/\">removal form</a>. This includes images made or altered with AI. You don't need an "
                    "account, and someone you've authorized can ask for you.</p>"
                    "<p>We will remove it, and any identical copies we know of, within 48 hours of a valid request. A "
                    "valid request has your name, a way to reach you, where the image is, and a statement that you "
                    "believe in good faith that it was shared without consent. The form asks for all of these.</p>"
                )),
                ("heading", "Copyright"),
                ("paragraph", (
                    '<p>If your work is on the hub without your permission, use the <a href="/removal/">removal form</a> '
                    "or write to our copyright agent: [FILL IN: name, postal address, phone and email of the agent "
                    "registered with the U.S. Copyright Office].</p>"
                    "<p>We remove material after a valid notice and tell the person who posted it. If they believe that "
                    "was a mistake, they can send us a counter-notice, and we may restore the material as copyright law "
                    "allows. We close the accounts of people who repeatedly infringe.</p>"
                )),
                ("heading", "Events and Bookings"),
                ("paragraph", (
                    "<p>Events are run by the people and venues who list them, not by us. They are responsible for "
                    "permits, safety, accessibility, tickets, refunds and what happens at the event. We don't check "
                    "every listing, so contact the venue if you need to be sure.</p>"
                    "<p>Bookings are agreements between the creator and the venue. We aren't a party to them, and we "
                    "aren't anyone's agent or employer.</p>"
                )),
                ("heading", "Payments"),
                ("paragraph", (
                    "<p>Purchases are processed by Stripe. Our Stripe account receives each payment, and Stripe "
                    "automatically passes the seller's share on to the seller's own Stripe account. If we charge "
                    "a platform fee, it is taken out first. Sellers are responsible for the products they list "
                    "and for delivering them.</p>"
                    "<p><b>Refunds.</b> If something is wrong with a purchase, please contact the seller first. "
                    "Sellers can't send a refund themselves, so once a refund is agreed, we issue it to the "
                    "buyer through Stripe. You can also contact us if you can't reach the seller.</p>"
                    "<p><b>Disputes.</b> If a buyer disputes a payment with their bank or card company, we "
                    "respond through Stripe and may ask the seller for information. The bank or card company "
                    "decides the outcome.</p>"
                    "<p>When a payment is refunded, or a dispute is decided for the buyer, we may take back the "
                    "seller's share of that payment, and access to any digital downloads from that purchase "
                    "ends.</p>"
                )),
                ("heading", "Selling"),
                ("paragraph", (
                    "<p>Sellers must be at least 18 and able to make a contract. You agree to describe your products "
                    "honestly, to ship or deliver what you sell within a reasonable time, and to sell only what you have "
                    "the right to sell.</p>"
                    "<p>Don't sell anything illegal, weapons, alcohol, tobacco, drugs, adult content, event tickets you "
                    "don't have the right to sell, or anything <a "
                    "href=\"https://stripe.com/legal/restricted-businesses\">Stripe doesn't allow</a>.</p>"
                    "<p>You are responsible for your own income taxes. Where the law makes us responsible for collecting "
                    "sales tax, we may add it to a purchase.</p>"
                )),
                ("heading", "Moderation and Appeals"),
                ("paragraph", (
                    '<p>If you break these terms or our <a href="/code-of-conduct/">Code of Conduct</a>, we may warn '
                    "you, remove content, or suspend or close your account. We may act without warning if someone could "
                    "be harmed or the law requires it.</p>"
                    "<p>While an account is suspended, you can't sign in, and your profiles, events, posts and products "
                    "are hidden. They come back if the suspension is lifted.</p>"
                    "<p>If you think we got it wrong, email <a "
                    'href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a> and tell us why. Where we '
                    "can, someone who wasn't involved in the first decision will look at it again.</p>"
                    "<p>We may report suspected crimes to the police. If the law requires it, or the police or a court "
                    "ask, we may suspend an account and keep what's in it, even if its owner asks us to delete it.</p>"
                )),
                ("heading", "Platform Availability"),
                ("paragraph", (
                    "<p>We aim to keep the hub available and reliable, but we can't promise uninterrupted access, and we "
                    "may change or stop parts of it. The hub is provided as is, without warranties of any kind.</p>"
                    "<p>As far as the law allows, we aren't liable for indirect losses, or for what members, sellers, "
                    "organizers or venues do. Nothing in these terms takes away rights that the law says can't be "
                    "waived.</p>"
                )),
                ("heading", "Law"),
                ("paragraph", (
                    "<p>Pennsylvania law applies to these terms, along with the federal law of the United States. Please "
                    "contact us first if there is a problem, so we can try to solve it together.</p>"
                )),
                ("heading", "Changes to These Terms"),
                ("paragraph", (
                    "<p>We may update these terms as the hub evolves. We'll announce significant changes on the blog or "
                    "by email before they apply. If you keep using the hub after that, you accept them.</p>"
                )),
                ("heading", "Open Source"),
                ("paragraph", (
                    "<p>The Oil Region Creative Hub software is open source under the AGPL-3.0 license. These terms "
                    "apply to this website, not to the software itself.</p>"
                    "<p>Questions? Contact us at <a "
                    'href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a>.</p>'
                )),
            ],
        )
        home.add_child(instance=tos)
        tos.save_revision().publish()

        # --- Privacy Policy ---
        privacy = ContentPage(
            title="Privacy Policy",
            slug="privacy",
            subtitle="What we collect, why, and how long we keep it.",
            body=[
                ("paragraph", (
                    "<p>This policy explains what information the Oil Region Creative Hub collects, how we use it, how "
                    "long we keep it, and the control you have over it. It's written in plain language on purpose.</p>"
                    "<p>The hub is run by [FILL IN: legal name of the person or company that runs the hub], in "
                    "Pennsylvania.</p>"
                )),
                ("heading", "What We Collect"),
                ("paragraph", (
                    "<p><b>Account information:</b> your email address, username, and a password (stored only as a "
                    "secure hash). Your username is public unless you set a display name in Preferences.</p>"
                    "<p><b>Profile and content:</b> anything you choose to add, such as your display name, bio, images, "
                    "media links, events, opportunities, community posts, endorsements, booking requests and RSVPs. Most of this is "
                    "public.</p>"
                    "<p><b>Your page and friends:</b> your page shows your name, what you write about yourself, and the creators "
                    "and venues you follow. Only friends you've accepted can see it, unless you show it to signed-in members. "
                    "Friends can also see the events you're going to, unless you turn that off in Preferences. We keep a list "
                    "of your friends and friend requests, which only you can see.</p>"
                    "<p><b>Mature work:</b> if you say you're 18 or older to see it, we keep that choice with your account. "
                    "It isn't public, we don't ask for your birth date, and you can turn it off in Preferences.</p>"
                    "<p><b>Addresses:</b> a venue's address is public and shown on the map. A creator's address is "
                    "optional and never shown publicly. We use it only to work out distances.</p>"
                    "<p><b>Purchases:</b> what you bought, your email address, and a shipping address if something is "
                    "being shipped.</p>"
                    "<p><b>View counts:</b> daily totals for profiles and events. These are counts, not a log of who "
                    "viewed what.</p>"
                    "<p><b>Feedback you send us:</b> your message, plus the page you were on, your browser, its window "
                    "size and the site's version, so we can find the problem. It's linked to your account if you're "
                    "signed in.</p>"
                    "<p><b>Reports and removal requests:</b> what you tell us, including your name and email address if "
                    "you give them.</p>"
                    "<p><b>Security data:</b> the IP address, browser and username of failed sign-ins, to stop break-in "
                    "attempts. We don't keep a list of successful sign-ins.</p>"
                    "<p><b>Server logs:</b> like most websites, our server notes the IP address, page and browser of "
                    "each visit. We use these only to fix problems and stop abuse, and don't link them to your "
                    "account.</p>"
                    "<p>We do <b>not</b> run advertising or track you across other websites.</p>"
                )),
                ("heading", "Cookies"),
                ("paragraph", (
                    '<p>We use cookies only to keep you signed in, protect forms, and show messages such as "Saved". '
                    "Your browser also remembers if you closed the preview banner. None of these are for advertising.</p>"
                )),
                ("heading", "How We Use It"),
                ("paragraph", (
                    "<p>To run the hub: show your profile in the directory, send the emails and notifications you've "
                    "chosen, connect creators and venues, complete purchases, and keep people and accounts safe. We "
                    "don't sell your data.</p>"
                    "<p>We check what you write against a list of words. Some can't be posted. Others can, but we get "
                    "a copy of the text so a person can look at it. We never get copies of booking messages this "
                    "way.</p>"
                )),
                ("heading", "Who Else Receives It"),
                ("paragraph", (
                    "<p>We share information only with services that help run the hub, and only what each one needs:</p>"
                    "<ul>"
                    "<li><b>Stripe</b> processes payments. Card details go straight to Stripe, and we never see or store "
                    "them.</li>"
                    "<li><b>Sellers</b> get the buyer's email address, and the shipping address if something needs to be "
                    "shipped.</li>"
                    "<li><b>OpenStreetMap</b> provides the maps, so its servers see your IP address when you view "
                    "one.</li>"
                    "<li><b>The U.S. Census Bureau and OpenStreetMap</b> turn addresses into map positions. We send them "
                    "the address, but not whose it is.</li>"
                    "<li><b>Cloudflare</b> may check that new sign-ups aren't robots, which involves your IP address and "
                    "browser.</li>"
                    "<li><b>Media sites</b> such as YouTube, Spotify and Bandcamp see your visit when a page shows one "
                    "of their players. Their own privacy policies apply.</li>"
                    "<li><b>Our hosting, email, backup and error-reporting services</b> store or carry data for us. We "
                    "leave names, email addresses and form contents out of error reports where we can.</li>"
                    "</ul>"
                    "<p>We may also disclose information if the law requires it, or where necessary to protect someone's "
                    "safety. The law requires us to report apparent child sexual exploitation to the National Center for "
                    "Missing and Exploited Children, which passes reports to the police. A report can include the content, "
                    "the account's details and IP addresses.</p>"
                )),
                ("heading", "How Long We Keep It"),
                ("paragraph", (
                    "<p>We keep the least we need:</p>"
                    "<ul>"
                    "<li><b>Your profile and content:</b> until you delete it or your account.</li>"
                    "<li><b>Edit history:</b> internal records of changes to profiles and listings, 180 days.</li>"
                    "<li><b>Notifications:</b> 90 days for ones you've read.</li>"
                    "<li><b>Failed sign-ins:</b> about a day.</li>"
                    "<li><b>Invitations to help manage a page:</b> the invited email address, until they accept or 30 "
                    "days have passed.</li>"
                    "<li><b>Server logs:</b> until newer entries replace them, which depends on how busy the site "
                    "is.</li>"
                    "<li><b>Feedback, reports and removal requests:</b> a year after we've dealt with them. If you "
                    "delete your account first, feedback stays but isn't linked to you.</li>"
                    "<li><b>Purchase records:</b> as long as tax and accounting rules require.</li>"
                    "<li><b>Safety log:</b> a short record of reports, blocks, removals and suspensions, kept even after "
                    "an account is deleted. It holds usernames and may quote a report. We use it only to keep the "
                    "community safe.</li>"
                    "<li><b>View counts:</b> kept as long-term statistics.</li>"
                    "<li><b>Legal holds:</b> if the law, the police or a court require us to keep an account's "
                    "information, we keep it until that ends. Until then, the clean-up of edit history, notifications, "
                    "feedback and reports stops for everyone, so those may be kept longer than it says here.</li>"
                    "<li><b>Backups:</b> deleted data stays in our backups until they are replaced.</li>"
                    "</ul>"
                )),
                ("heading", "Your Controls"),
                ("paragraph", (
                    "<p><b>Edit or delete your content</b> at any time.</p>"
                    "<p><b>Block someone</b> from their profile to stop them contacting or following you. It takes "
                    "effect right away.</p>"
                    "<p><b>Ask us to remove something</b> about you, such as a private detail or an image, with the <a "
                    "href=\"/removal/\">removal form</a>. If a listing about you was added by us and shouldn't be here, "
                    "use the \"Shouldn't be here?\" link on it. You don't need an account for either.</p>"
                    "<p><b>Choose your emails and notifications</b> in Preferences.</p>"
                    "<p><b>Ask for a copy</b> of your information, or for a correction, at <a "
                    'href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a>.</p>'
                )),
                ("heading", "Deleting Your Account"),
                ("paragraph", (
                    "<p>You can delete your account from Preferences (type DELETE to confirm). If you sell, ship any "
                    "open orders first. Deleting permanently removes your account, your profiles and content, and the "
                    "edit history tied to you. Files you uploaded and addresses you entered are erased too, unless "
                    "something else on the site still uses them, such as someone else's copy of your event. If you "
                    "added events that are still to come, we tell the people who planned to be there.</p>"
                    "<p>You can also delete a single page from its edit page and keep your account. The page's content "
                    "and edit history are erased in the same way. Events at a deleted venue keep its name.</p>"
                    "<p>If other people help manage one of your pages, you choose whether to hand it to one of them or "
                    "delete it. A page you hand over keeps its content, events, and booking requests.</p>"
                    "<p>Some things remain: purchase records, the safety log, and backups, as described above. An "
                    "account on a legal hold can't be deleted until the hold ends.</p>"
                )),
                ("heading", "Children"),
                ("paragraph", (
                    "<p>The hub isn't for children under 13. If you believe a child under 13 has an account, tell us at "
                    "<a href=\"mailto:feedback@oilregionindie.com\">feedback@oilregionindie.com</a> and we'll delete "
                    "it.</p>"
                )),
                ("heading", "If Something Goes Wrong"),
                ("paragraph", (
                    "<p>If your personal information is exposed in a security breach, we'll tell you as the law "
                    "requires.</p>"
                )),
                ("heading", "Changes and Contact"),
                ("paragraph", (
                    "<p>We may update this policy as the hub evolves, and will announce significant changes. Questions "
                    "about your data? Contact us at <a "
                    'href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a>.</p>'
                )),
            ],
        )
        home.add_child(instance=privacy)
        privacy.save_revision().publish()

        # --- Code of Conduct ---
        coc = ContentPage(
            title="Code of Conduct",
            slug="code-of-conduct",
            subtitle="How we treat each other in this community.",
            body=[
                ("paragraph", (
                    "<p>The Oil Region Creative Hub exists to connect independent creators, venues, and fans. "
                    "This code of conduct applies to all interactions on the platform — profiles, community posts, "
                    "booking requests, endorsements, and messages.</p>"
                )),
                ("heading", "Be Respectful"),
                ("paragraph", (
                    "<p>Treat everyone with the same respect you'd show a fellow artist at a show or a neighbor "
                    "on Seneca Street. Disagreement is fine; personal attacks, insults, and harassment are not.</p>"
                )),
                ("heading", "Be Honest"),
                ("paragraph", (
                    "<p>Represent yourself and your work accurately. Don't impersonate other creators, "
                    "misrepresent your skills or experience, or post misleading information about venues or events.</p>"
                )),
                ("heading", "Be Constructive"),
                ("paragraph", (
                    "<p>Community posts and endorsements should contribute positively. Share opportunities, "
                    "ask questions, offer help, celebrate each other's work. If you have a concern about "
                    "a creator or venue, consider raising it with them first, such as with private feedback on "
                    "the booking. Honest criticism is fine. Personal attacks aren't.</p>"
                )),
                ("heading", "No Discrimination"),
                ("paragraph", (
                    "<p>This platform welcomes people of all backgrounds, identities, and experience levels. "
                    "Discrimination based on race, gender, sexuality, religion, disability, age, or any other "
                    "characteristic will not be tolerated.</p>"
                )),
                ("heading", "Respect Privacy and Consent"),
                ("paragraph", (
                    "<p>Don't share someone's private information, such as a home address, phone number or legal name, "
                    "without their permission. Ask before posting photos of people, especially children.</p>"
                    "<p>Never post intimate images of anyone without their consent, including AI-made ones, or sexual "
                    "content involving anyone under 18.</p>"
                )),
                ("heading", "Mature Work"),
                ("paragraph", (
                    "<p>Artistic nudity is allowed if it's marked Mature. Sexually explicit content isn't allowed. "
                    "Mark anything else meant for adults as Mature too.</p>"
                    "<p>You can mark the work you add to a creator profile. Only members who say they're 18 or older see "
                    "it. Everything else has to suit all ages, including titles, profile and header pictures, event, "
                    "venue and product pictures, and community posts.</p>"
                    "<p>If you're under 18, don't post mature work or say that you're older to see it. Nobody under 18 "
                    "may be shown in mature work.</p>"
                    "<p>If you see work that should be marked, choose \"Report\" under it. We may mark it, or take it "
                    "down.</p>"
                )),
                ("heading", "No Spam or Self-Promotion Abuse"),
                ("paragraph", (
                    "<p>Your profile is the place to showcase your work. Community posts should be conversations, "
                    "not advertisements. Occasional sharing of your own events or releases is welcome; "
                    "flooding the feed with promotional content is not.</p>"
                    "<p>Events are for something happening: a show, a class, an exhibit, a market. Regular menus, "
                    "drink specials, and sales belong on your own page, not in the event listings or the community. "
                    "A special that goes with a real event is fine to mention in its description. "
                    "We may take down listings that don't fit.</p>"
                )),
                ("heading", "Protecting Yourself"),
                ("paragraph", (
                    "<p>You don't have to wait for us to act. You can protect yourself directly:</p>"
                    "<ul>"
                    "<li><b>Block</b> anyone from their profile to immediately cut off their ability to contact or "
                    "follow you — it takes effect right away, no review needed.</li>"
                    "<li><b>Request removal</b> of an unclaimed listing that's about you and shouldn't be here, using "
                    "the \"Shouldn't be here?\" link on it.</li>"
                    "</ul>"
                )),
                ("heading", "Reporting and Enforcement"),
                ("paragraph", (
                    "<p>If you see behavior that violates this code of conduct, please use the \"Report\" link on any "
                    "profile, event, post or product. Without an account, or for an intimate image or a copyright "
                    'problem, use the <a href="/removal/">removal form</a>. Reports are reviewed by a small volunteer '
                    "team, so response times can vary. If you need protection right now, use <b>Block</b>. If someone "
                    "is in danger, call 911.</p>"
                    "<p>Please report honestly. Don't retaliate against anyone for making a report, and don't use "
                    "reports to harass someone.</p>"
                    "<p>Depending on the severity, our responses may include:</p>"
                    "<ul>"
                    "<li>A private warning</li>"
                    "<li>Removal of the offending content</li>"
                    "<li>Temporary or permanent account suspension</li>"
                    "</ul>"
                    "<p>Safety-related actions are logged so enforcement stays accountable and consistent. We aim to be "
                    "fair and proportionate, and to keep this a community where everyone feels welcome to participate.</p>"
                )),
                ("heading", "Appeals and Reports About Us"),
                ("paragraph", (
                    "<p>If you think a decision was wrong, email <a "
                    'href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a> and tell us why. Where we '
                    "can, someone who wasn't involved will look at it again.</p>"
                    "<p>If your report is about one of the people who run the hub, say so. They won't handle it, unless "
                    "there is nobody else who can.</p>"
                )),
                ("paragraph", (
                    "<p>This code of conduct may be updated as the community grows. See also our "
                    '<a href="/privacy/">Privacy Policy</a> for how we handle your data. '
                    "Questions or concerns? Reach out at "
                    '<a href="mailto:feedback@oilregionindie.com">feedback@oilregionindie.com</a>.</p>'
                )),
            ],
        )
        home.add_child(instance=coc)
        coc.save_revision().publish()

        # --- Help page ---
        help_page = ContentPage(
            title="Help",
            slug="help",
            subtitle="How to use the Oil Region Creative Hub.",
            body=[
                ("heading", "Getting Started"),
                ("paragraph", (
                    "<p><b>How do I create a creator profile?</b><br>"
                    "Sign up with your email and username, verify your email, then choose "
                    "\"Create a creator profile\" from the welcome page. A step-by-step wizard "
                    "will walk you through adding your name, skills, bio, and images. "
                    "Your profile starts as a draft — submit it for review and we'll publish it within 48 hours.</p>"
                    "<p><b>How do I register a venue?</b><br>"
                    "Choose \"Register a venue\" from the welcome page. The wizard guides you through "
                    "your venue details, address, amenities, and description. Submit for review when ready.</p>"
                    "<p><b>Can I put the hub on my phone's home screen?</b><br>"
                    "Yes, and there's nothing to download. The "
                    "<a href=\"/app/\">Get the App</a> page shows the steps for your device.</p>"
                    "<p><b>Do I need a profile to browse?</b><br>"
                    "No. The creator directory, venue directory, events, map, calendar, and community "
                    "are all publicly visible. You only need an account to create a profile, post, or interact.</p>"
                )),
                ("heading", "Profiles"),
                ("paragraph", (
                    "<p><b>What does \"added by the hub team\" mean on a profile?</b><br>"
                    "To keep the directory complete from day one, we've added listings for "
                    "local venues and creators who haven't joined yet. If one of them is you, "
                    "click \"Claim this profile\" (sign in first if you haven't) — we'll verify "
                    "and connect it to your account, and you'll get an email when it's done.</p>"
                    "<p><b>Can my band or collective list members who aren't on the hub?</b><br>"
                    "Yes — members can appear on your profile by name even without an account. "
                    "Contact us to update your lineup, and if a member joins later we can "
                    "connect their listing to their new profile.</p>"
                    "<p><b>Can I have more than one profile?</b><br>"
                    "You can have one personal profile, plus a page for each band or collective you run. "
                    "If you do several kinds of work, put them all on your personal profile, so people find "
                    "you once. To add a band or collective, open your edit page and choose \"Add another page.\" "
                    "Each page is reviewed, and has its own followers and booking requests.</p>"
                    "<p><b>Can someone help me run my page?</b><br>"
                    "Yes. Once your page is published, open its edit page, choose the Managers tab, and "
                    "invite them by email. If they accept, they can edit the page and handle its booking "
                    "requests. They can't see your sales, invite others, or delete the page. You can remove "
                    "a manager at any time, and they can leave from the same tab.</p>"
                    "<p><b>How does the review process work?</b><br>"
                    "New profiles start as drafts. When you're ready, click \"Submit for Review\" — "
                    "you'll find this on the Basics tab of your edit page, or in the notification banner "
                    "on other pages. We review and publish profiles within 48 hours. "
                    "You'll receive a notification when your profile goes live.</p>"
                    "<p><b>Can I preview my profile before it's published?</b><br>"
                    "Yes. Visit your profile URL while logged in — you'll see a preview banner. "
                    "Other users will see a 404 until it's published.</p>"
                    "<p><b>How do I edit my profile?</b><br>"
                    "Your edit page is organized into tabs: Basics, Skills & Genres, About, Images, "
                    "Availability, Social Links, and Media. Each section saves independently.</p>"
                    "<p><b>Can I add skills or genres not in the list?</b><br>"
                    "Yes. Use the searchable skill and genre selectors to find existing options, "
                    "and use the \"Other Skills\" and \"Other Genres\" text fields for anything not listed.</p>"
                    "<p><b>How do I see my profile stats?</b><br>"
                    "Click \"Profile Stats\" in the menu to see view counts, follower count, "
                    "and a daily views chart for the last 30 days.</p>"
                )),
                ("heading", "Finding Creators & Venues"),
                ("paragraph", (
                    "<p><b>How do I search?</b><br>"
                    "Use the search icon in the navigation bar for a global search across "
                    "creators, venues, events, opportunities, and community posts. Each directory also has "
                    "its own filters — you can filter by discipline, skill, genre, location, "
                    "availability, and more. Active filters appear as removable pills above the results.</p>"
                    "<p><b>Is there a map?</b><br>"
                    "Yes. Click \"Map\" in the navigation to see an interactive map of "
                    "venues and upcoming events. Venues appear as gold dots, "
                    "and events happening somewhere other than a listed venue — street fairs, pop-up "
                    "shows — as purple dots. Click a venue's dot to see its upcoming shows. "
                    "When dots sit close together they group into a numbered bubble — click it "
                    "to zoom in and separate them.</p>"
                )),
                ("heading", "Events"),
                ("paragraph", (
                    "<p><b>How do I create an event?</b><br>"
                    "Click \"Create Event\" in the menu. A wizard walks you through the basics, "
                    "date and time, and details (free/paid, virtual, poster image). "
                    "After creating, you can manage the lineup from the event edit page.</p>"
                    "<p><b>Can I say who an event is for?</b><br>"
                    "Yes. Choose <b>All ages</b>, <b>18+</b> or <b>21+</b> when you create or edit it. "
                    "If an event doesn't show an age, ask the venue before bringing anyone under 21.</p>"
                    "<p><b>What if the event isn't at a listed venue?</b><br>"
                    "Leave the venue blank and name the location instead — a street, a park, "
                    "a one-off spot. You can optionally add an address, which shows publicly "
                    "with a directions link; leave it off for locations that shouldn't share "
                    "an address, like house shows. If a spot hosts events regularly, ask us "
                    "to add it to the venue directory instead.</p>"
                    "<p><b>Can the lineup include acts that aren't on the hub?</b><br>"
                    "Yes. When adding to a lineup, either pick a creator from the hub or type "
                    "a guest performer's name — touring acts and one-off guests appear on the "
                    "bill by name.</p>"
                    "<p><b>Someone added me to a lineup. How do I answer?</b><br>"
                    "Open the event, or <a href=\"/events/my-events/\">My Events</a>, and choose <b>Confirm</b> or "
                    "<b>Take me off</b>. Only you can confirm your slot. Until you do, the lineup shows it as TBC.</p>"
                    "<p><b>Where do I put our daily specials?</b><br>"
                    "On your venue page, choose <b>What's on now</b>. Write a short note and pick the last day to "
                    "show it, and it disappears by itself. It appears only on your page, not in the event listings.</p>"
                    "<p><b>Can I show my venue's merch?</b><br>"
                    "Yes. On your venue page, choose <b>Featured</b> to add up to six items, each with a photo. "
                    "You can add a price, and a link or a note about where to get it. "
                    "You handle the sale yourself, not through this site.</p>"
                    "<p><b>Someone listed an event at my venue. Can I remove it?</b><br>"
                    "Yes. We notify you when it's listed. Open the event and choose <b>Remove from venue</b>. "
                    "The event stays up without a location, and can't be listed at your venue again.</p>"
                    "<p><b>Why is my event waiting for approval?</b><br>"
                    "We check the first event from each new account before it goes public. "
                    "You'll get a notification when it's approved.</p>"
                    "<p><b>What if an event is cancelled, postponed, moved, or gets a new date?</b><br>"
                    "Edit the event and change its status, date, or location. "
                    "A cancelled, postponed, or moved event stays listed with a badge (Cancelled, Postponed, or New location, "
                    "showing where it moved from). Followers of the organizers, performers on the "
                    "lineup, and anyone who said they're going or interested are notified automatically.</p>"
                    "<p><b>Can I delete an event, or change who organizes it?</b><br>"
                    "Yes, if you added it or own the page that organizes it. Both are on the event's edit page. "
                    "If people may be planning to come, change its status to Cancelled instead of deleting it. "
                    "If you delete a coming event, we tell the performers and anyone who said they're going or "
                    "interested. You can choose the organizer if you run more than one page.</p>"
                    "<p><b>What about festivals and multi-venue events?</b><br>"
                    "Events can be grouped into a series — a festival across several venues, or "
                    "a pop-up crawl across a neighborhood — with its own page listing every show. "
                    "Contact us to set up a series for your event.</p>"
                    "<p><b>Is there a calendar view?</b><br>"
                    "Yes. From the events listing, click \"Calendar View\" to see a monthly grid "
                    "with events on their dates. Navigate between months with the arrows.</p>"
                    "<p><b>Can I see events in my own calendar?</b><br>"
                    "Yes. Click \"Subscribe\" on the events listing or calendar, and choose your calendar app. "
                    "New events and changes then appear there by themselves, usually within a day.</p>"
                )),
                ("heading", "Booking Requests"),
                ("paragraph", (
                    "<p><b>How do booking requests work?</b><br>"
                    "Creators can request to book at a venue (\"Request to Book\" on a venue's page), "
                    "and venues can invite creators (\"Invite to Book\" on a creator's page). "
                    "The form lets you choose the event type, preferred dates, and write a message. "
                    "The receiving party can accept or decline from their booking inbox. "
                    "If the page says they aren't taking requests, its owner has booking requests "
                    "switched off. To change your own, open the Availability tab on your edit page.</p>"
                    "<p><b>Where do I see my booking requests?</b><br>"
                    "Click \"Booking Requests\" in the menu. You'll see requests needing your response, "
                    "requests you've sent, and past requests. You can search and filter by status. "
                    "A badge in the menu shows how many need your attention.</p>"
                    "<p><b>What happens when a booking is accepted?</b><br>"
                    "Both parties see each other's contact information. A \"Create Event\" button "
                    "appears to quickly set up the event from the booking details. Both parties "
                    "can leave private feedback and write public endorsements.</p>"
                    "<p><b>Why can't I send a booking request to a particular listing?</b><br>"
                    "Listings added by the hub team (marked \"Is this you?\") can't receive "
                    "booking requests until their owner claims them — there's no one behind "
                    "them yet to answer. Use the listing's public contact info in the meantime.</p>"
                )),
                ("heading", "Community"),
                ("paragraph", (
                    "<p><b>What are community posts for?</b><br>"
                    "Share announcements, discussions, and reviews with the community. "
                    "Not for spam or self-promotion — your profile is the place to showcase your work. "
                    "Please follow our <a href=\"/code-of-conduct/\">Code of Conduct</a>.</p>"
                    "<p><b>Where do I find calls for art, gigs, and grants?</b><br>"
                    "On the <a href=\"/opportunities/\">Opportunities</a> page. Each one says what it pays, what it "
                    "costs, and the last day to apply, then leaves the list after that day. You don't need an account "
                    "to read them. You apply to the people offering it, not through the hub.</p>"
                    "<p><b>How do I post an opportunity?</b><br>"
                    "Sign in and choose \"Post one\" on the Opportunities page. If your account is new, an admin may "
                    "check your first one before it's public. When the spot is filled, open it and choose "
                    "\"Mark as closed.\"</p>"
                    "<p><b>How do I follow creators or venues?</b><br>"
                    "Visit a creator or venue profile and click the \"Follow\" button. "
                    "We'll tell you when they have a new event, and their coming events are in My Plans. To see or change who you "
                    "follow, open My Plans and choose \"Following.\"</p>"
                    "<p><b>Where are the events I'm going to?</b><br>"
                    "In My Plans, in the menu. Choose \"Going\" or \"Interested\" on an event to add it. We'll tell you if "
                    "it moves, changes time, or is cancelled, and remind you the day before.</p>"
                    "<p><b>How do I add friends?</b><br>"
                    "Open My Plans, choose \"Friends,\" and send your friend link to people you know. When you both agree, "
                    "you can see which events each other is going to. Nobody can search for members. In Preferences, you "
                    "can hide your events from friends, or show your page to signed-in members so they can ask too.</p>"
                    "<p><b>How do I change the name people see?</b><br>"
                    "Go to Preferences in the menu and set a display name. It replaces your username on your posts and "
                    "replies. Your creator and venue pages have their own names.</p>"
                    "<p><b>Can I control email notifications?</b><br>"
                    "Yes. Go to Preferences in the menu to turn the weekly digest, event reminders and new event notices on or off.</p>"
                    "<p><b>Why is some work hidden?</b><br>"
                    "Its creator marked it Mature, which means it's for adults. If you're 18 or older, sign in and choose "
                    "to show it. You can change this in Preferences.</p>"
                    "<p><b>How do I mark my work as Mature?</b><br>"
                    "Edit your profile, then tick \"Mature\" when you add or edit the work. The "
                    "<a href=\"/code-of-conduct/\">Code of Conduct</a> says what's allowed.</p>"
                )),
                ("heading", "Selling Products"),
                ("paragraph", (
                    "<p><b>How do I sell through the platform?</b><br>"
                    "You can add products and set up your shop from \"My Products\" in the menu — "
                    "no payment setup required to get started. When you're ready to accept payments, "
                    "connect with Stripe from the setup page (click \"Set Up Payments\" on your edit page). "
                    "Buyers pay through the hub's Stripe account, and Stripe automatically passes your share "
                    "on to yours.</p>"
                    "<p><b>Can I sell digital products?</b><br>"
                    "Yes. Mark a product as digital and upload the file. After purchase, buyers "
                    "receive an email with their download links — no account needed. If a "
                    "purchase is refunded, download access is revoked automatically.</p>"
                    "<p><b>How do I refund a buyer?</b><br>"
                    "Contact us and we'll do it. Refunds are made from our side of the payment, "
                    "so you can't make one from your own Stripe account. Your share of the payment "
                    "is normally taken back when the buyer is refunded.</p>"
                    "<p><b>Can I group products together?</b><br>"
                    "Yes. Create a product group from \"My Products.\" Groups can be either a "
                    "\"Collection\" (items also sold on their own, like the songs on an album) "
                    "or a \"Set\" (items that belong together, like a tea set). Buyers can't pay for a whole "
                    "group online yet, so its page asks them to contact you.</p>"
                    "<p><b>How do I handle shipping?</b><br>"
                    "Set a flat-rate shipping cost on each physical product. After a buyer purchases, "
                    "you'll see their shipping address in your order detail view. Mark items as shipped "
                    "with an optional tracking number — the buyer gets notified by email.</p>"
                    "<p><b>What if I sell something outside the platform?</b><br>"
                    "Use the \"Sold\" button on your products page to mark a physical item as sold out. "
                    "You can restock later with a specific quantity or set it back to unlimited.</p>"
                    "<p><b>Can I delete a product?</b><br>"
                    "Yes, from its edit page, unless a buyer is waiting for it or has bought it as a download. "
                    "You can always hide it from your shop by unticking \"Active.\"</p>"
                )),
                ("heading", "Account & Privacy"),
                ("paragraph", (
                    "<p><b>How do I change my password?</b><br>"
                    "Go to Preferences in the menu and click \"Change password.\"</p>"
                    "<p><b>How do I block someone?</b><br>"
                    "Open their profile and click <b>Block</b>. It takes effect immediately — they can no "
                    "longer contact or follow you, and you won't be notified about them. No review or waiting.</p>"
                    "<p><b>Someone listed me without my consent — how do I get it removed?</b><br>"
                    "If it's an unclaimed listing the hub team added, use the \"Shouldn't be here?\" link on it "
                    "to request removal. No account needed; an admin will review and take it down.</p>"
                    "<p><b>How do I report a problem?</b><br>"
                    "Use the \"Report\" link on any profile, event, opportunity, community post, or product, or visit our "
                    "<a href=\"/feedback/\">feedback page</a> to submit a bug report or feature request.</p>"
                    "<p><b>Can I delete one page and keep my account?</b><br>"
                    "Yes. Open the page's edit page and choose \"Delete it\" at the bottom. You'll see what goes "
                    "with it before you confirm.</p>"
                    "<p><b>How do I delete my account?</b><br>"
                    "Go to Preferences, scroll to the bottom, and click \"Delete my account.\" Type DELETE to "
                    "confirm. This permanently removes your account, your content, and the internal edit "
                    "history tied to you.</p>"
                    "<p><b>What data do you collect and how long do you keep it?</b><br>"
                    "See our <a href=\"/privacy/\">Privacy Policy</a> for the full picture — what we collect, "
                    "how we use it, and our retention schedule.</p>"
                )),
            ],
        )
        home.add_child(instance=help_page)
        help_page.save_revision().publish()

        # --- Blog index ---
        blog_index = BlogIndexPage(
            title="Blog",
            slug="blog",
            intro="<p>News, creator spotlights, and updates from the Oil Region Creative Hub.</p>",
        )
        home.add_child(instance=blog_index)
        blog_index.save_revision().publish()

        # --- Sample blog post ---
        post = BlogPost(
            title="Welcome to the Hub",
            slug="welcome",
            subtitle="A new home for the Oil Region creative community.",
            body=[
                ("paragraph", (
                    "<p>After twelve years of bringing independent creators together for one night each summer, "
                    "we're building something that lasts year-round. The Oil Region Creative Hub is a platform "
                    "where musicians, visual artists, jewelers, ceramicists, photographers, and makers of all kinds "
                    "can share their work, connect with venues, and find each other.</p>"
                )),
                ("paragraph", (
                    "<p>If you performed at the festival, sold your work at the street fair, or came out to "
                    "support the scene — this is your home. Create a profile, share your work, and help us "
                    "grow this community.</p>"
                )),
            ],
            author_name="Jerome Wincek",
            tags="announcement, launch",
        )
        blog_index.add_child(instance=post)
        post.save_revision().publish()

        # --- Update default site ---
        Site.objects.update_or_create(
            is_default_site=True,
            defaults={
                "root_page": home,
                "hostname": "localhost",
                "site_name": "Oil Region Creative Hub",
            },
        )

        self.stdout.write(self.style.SUCCESS(
            f"  Created {Page.objects.count() - 1} pages (home, about, feedback, terms, code of conduct, help, blog, 1 post)"
        ))
        self.stdout.write(self.style.SUCCESS("\nSample content seeding complete!"))
