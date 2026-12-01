
from django.test import TestCase
from rest_framework.test import APIClient
from django.core.files.uploadedfile import SimpleUploadedFile

from .models import Review, ReviewLabel


class ReviewApiTests(TestCase):

    def setUp(self):
        self.client = APIClient()

    def test_health(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)

    def test_import_and_export(self):
        content = (
            "review_id,date,city,platform,rating,review_text\n"
            "TST-1,2026-01-01,Pune,android,1,Delivery was late\n"
        )

        csv_file = SimpleUploadedFile(
            "reviews.csv",
            content.encode("utf-8"),
            content_type="text/csv"
        )

        response = self.client.post(
            "/api/import",
            {"file": csv_file},
            format="multipart"
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Review.objects.count(), 1)

        review = Review.objects.get()

        ReviewLabel.objects.create(
            review=review,
            theme="Delivery",
            sub_theme="Time",
            sentiment="negative"
        )

        exported = self.client.get("/api/export/labels.csv")

        self.assertEqual(exported.status_code, 200)
        self.assertIn(
            b"review_id,theme,sub_theme,sentiment",
            exported.content
        )
        self.assertIn(
            b"TST-1,Delivery,Time,negative",
            exported.content
        )
