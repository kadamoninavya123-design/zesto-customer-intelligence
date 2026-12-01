from django.db import models

class Review(models.Model):
    review_id = models.CharField(max_length=80, unique=True)
    date = models.DateField()
    city = models.CharField(max_length=100)
    platform = models.CharField(max_length=40)
    rating = models.PositiveSmallIntegerField()
    review_text = models.TextField()
    imported_at = models.DateTimeField(auto_now_add=True)

class ReviewLabel(models.Model):
    review = models.ForeignKey(Review, related_name="labels", on_delete=models.CASCADE)
    theme = models.CharField(max_length=120)
    sub_theme = models.CharField(max_length=120)
    sentiment = models.CharField(max_length=10)
    confidence = models.FloatField(default=0.0)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["review", "theme", "sub_theme"], name="unique_review_label")]
        ordering = ["theme", "sub_theme"]
