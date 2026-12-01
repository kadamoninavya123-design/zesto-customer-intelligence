from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
      migrations.CreateModel(name="Review", fields=[
        ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
        ("review_id",models.CharField(max_length=80,unique=True)),("date",models.DateField()),
        ("city",models.CharField(max_length=100)),("platform",models.CharField(max_length=40)),
        ("rating",models.PositiveSmallIntegerField()),("review_text",models.TextField()),
        ("imported_at",models.DateTimeField(auto_now_add=True))]),
      migrations.CreateModel(name="ReviewLabel",fields=[
        ("id",models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name="ID")),
        ("theme",models.CharField(max_length=120)),("sub_theme",models.CharField(max_length=120)),
        ("sentiment",models.CharField(max_length=10)),("confidence",models.FloatField(default=0.0)),
        ("review",models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name="labels",to="reviews.review"))]),
      migrations.AddConstraint(model_name="reviewlabel",constraint=models.UniqueConstraint(fields=("review","theme","sub_theme"),name="unique_review_label"))
    ]
