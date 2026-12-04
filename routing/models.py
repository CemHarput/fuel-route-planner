from django.db import models


class FuelStation(models.Model):
    """A truck stop with its retail diesel price and approximate coordinates.

    Coordinates come from an offline GeoNames city/state lookup and are NULL
    when the city could not be matched.
    """

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, db_index=True)
    retail_price = models.DecimalField(max_digits=12, decimal_places=8)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ['opis_id']
        indexes = [models.Index(fields=['latitude', 'longitude'])]

    def __str__(self):
        return f'{self.name} ({self.city}, {self.state}) #{self.opis_id}'
