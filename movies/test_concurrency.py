
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch

from django.test import TransactionTestCase, Client
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from .models import Movie, Theater, Seat, BookingSeat


class SeatBookingConcurrencyTest(TransactionTestCase):

    def setUp(self):
        User = get_user_model()

        self.user1 = User.objects.create_user(
            username="testuser1",
            password="testpassword123"
        )

        self.user2 = User.objects.create_user(
            username="testuser2",
            password="testpassword123"
        )

        self.movie = Movie.objects.create(
            name="Concurrency Test Movie",
            image="movies/concurrency-test.jpg"
        )

        self.theater = Theater.objects.create(
            name="Concurrency Test Theater",
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city="Nashik",
            ticket_price=Decimal("200.00")
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1"
        )

        self.barrier = Barrier(2)

    # This method must be inside the test class.
    def make_booking_request(self, user_id):

        close_old_connections()

        try:
            # Both users start their requests together.
            self.barrier.wait(timeout=30)

            User = get_user_model()
            user = User.objects.get(id=user_id)

            client = Client()
            client.force_login(user)

            response = client.post(
                reverse(
                    "book_seats",
                    kwargs={"theater_id": self.theater.id}
                ),
                {"seats": [str(self.seat.id)]}
            )

            return response.content.decode(errors="replace")

        except Exception as error:
            return (
                f"THREAD ERROR: {type(error).__name__}: {error}"
            )

        finally:
            close_old_connections()

    # This test method must also be directly inside the test class.
    @patch("movies.views.render")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_two_users_cannot_book_same_seat(
        self,
        mock_razorpay,
        mock_render
    ):

        mock_razorpay.return_value = (
            SimpleNamespace(
                amount=Decimal("200.00"),
                currency="INR"
            ),
            {"id": "order_test_only"}
        )

        mock_render.side_effect = (
            lambda request, template, context:
            HttpResponse(context.get("error", "SUCCESS"))
        )

        with ThreadPoolExecutor(max_workers=2) as executor:

            future1 = executor.submit(
                self.make_booking_request,
                self.user1.id
            )

            future2 = executor.submit(
                self.make_booking_request,
                self.user2.id
            )

            result1 = future1.result(timeout=40)
            result2 = future2.result(timeout=40)

        booking_count = BookingSeat.objects.filter(
            seat=self.seat
        ).count()

        print("\nUSER 1 RESPONSE:", result1)
        print("\nUSER 2 RESPONSE:", result2)
        print("\nBOOKING ASSOCIATIONS:", booking_count)

        self.assertLessEqual(
            booking_count,
            1,
            "The same seat was assigned to multiple bookings!"
        )

        self.assertEqual(
            booking_count,
            1,
            "Neither request successfully reserved the seat. "
            "Check for SQLite database-lock errors."
        )

        self.assertEqual(
            mock_razorpay.call_count,
            1
        )
