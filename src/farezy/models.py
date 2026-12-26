"""Inputs and outputs of the tools. The same models can describe the tools to an AI model."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

FARE_NOTICE = "Fares can change and are not guaranteed until the ticket is issued."
TEST_NOTICE = "These are test prices, not real ones, even where the airline is real. " + FARE_NOTICE

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Language = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]
Passengers = Annotated[int, Field(ge=1, le=9, description="Groups of 10 or more go to a human")]


LONG_NUMBER = re.compile(r"\d(?:[\s.\-]*\d){12,}")
CARD_REMOVED = "[number removed because it looked like a payment card]"


def has_card_number(text: str) -> bool:
    """True if the text holds 13 to 19 digits, spaced or not, that pass the card checksum."""
    for run in LONG_NUMBER.findall(text):
        digits = [int(c) for c in run if c.isdigit()]
        for size in range(13, 20):
            for start in range(len(digits) - size + 1):
                window = digits[start : start + size][::-1]
                doubled = (sum(divmod(2 * d, 10)) for d in window[1::2])
                if (sum(window[::2]) + sum(doubled)) % 10 == 0:
                    return True
    return False


def remove_card_numbers(text: str) -> str:
    return LONG_NUMBER.sub(lambda m: CARD_REMOVED if has_card_number(m[0]) else m[0], text)


def clean_contact(value: str) -> str:
    """Return a tidy email address or phone number, or raise ValueError."""
    value = value.strip()
    if "@" in value:
        if len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+", value) or has_card_number(value):
            raise ValueError("That email address does not look right")
        return value.lower()
    phone = re.sub(r"[\s().\-]", "", value)
    # Longer numbers need a country code, which also keeps card numbers out.
    if not re.fullmatch(r"\+[1-9]\d{7,14}|\d{7,12}", phone, re.ASCII):
        raise ValueError("Give an email address, or a phone number with its country code")
    return phone


class Input(BaseModel):
    # Error text must not repeat what the traveler said, which could be a card number.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class FareSearch(Input):
    origin: Text = Field(description="City name or 3-letter airport code")
    destination: Text = Field(description="City name or 3-letter airport code")
    depart_date: date = Field(description="YYYY-MM-DD")
    return_date: date | None = Field(None, description="YYYY-MM-DD, only if the traveler gave one. Leave out for one way")
    flex_days: int = Field(0, ge=0, le=7, description="Days earlier or later that also work, for both dates")
    max_stops: int | None = Field(None, ge=0, le=3, description="Most stops allowed in each direction")
    include_nearby: bool = Field(False, description="Also search nearby airports in the same country")
    passengers: Passengers = 1

    @model_validator(mode="after")
    def _dates_in_order(self):
        if self.return_date and self.return_date < self.depart_date:
            raise ValueError("The return date is before the departure date")
        return self


class CheapestDates(Input):
    origin: Text = Field(description="City name or 3-letter airport code")
    destination: Text = Field(description="City name or 3-letter airport code")
    month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$", description="Year and month, such as 2027-03")
    trip_nights: int | None = Field(None, ge=1, le=60, description="Nights away, only if the traveler said how many. Leave out for one way")
    max_stops: int | None = Field(None, ge=0, le=3)


class NearbySearch(Input):
    city: Text = Field(description="City name or 3-letter airport code")


class PolicyQuestion(Input):
    question: Annotated[str, StringConstraints(max_length=500)] = Field(description="The question, in English")


class BookingRequest(Input):
    name: Text
    contact: str = Field(max_length=254, description="Email address or phone number")
    itinerary_id: Annotated[str, StringConstraints(max_length=120)]
    passengers: Passengers = 1
    notes: Notes = ""
    language: Language = Field("en", description="Language code for the human's reply, such as en, hi or te")

    _contact = field_validator("contact")(clean_contact)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if any(c.isdigit() for c in value) or not any(c.isalpha() for c in value):
            raise ValueError("A name must have letters and no digits")
        return value

    @field_validator("notes")
    @classmethod
    def _no_card(cls, value: str) -> str:
        if has_card_number(value):
            raise ValueError("Card numbers cannot be accepted")
        return value


class Handoff(Input):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    name: Text | None = Field(None, description="Only if the traveler gave it")
    contact: str | None = Field(None, max_length=254)
    booking_reference: Annotated[str, StringConstraints(max_length=20)] | None = None
    language: Language = Field("en", description="Language code for the human's reply, such as en, hi or te")

    @field_validator("contact")
    @classmethod
    def _contact(cls, value: str | None) -> str | None:
        return clean_contact(value) if value else None

    @field_validator("reason", "name")
    @classmethod
    def _no_card(cls, value: str | None) -> str | None:
        if value and has_card_number(value):
            raise ValueError("Card numbers cannot be accepted")
        return value


class Flight(BaseModel):
    origin: str
    origin_city: str
    destination: str
    destination_city: str
    departs: datetime = Field(description="Local time at the origin")
    arrives: datetime = Field(description="Local time at the destination")
    duration_minutes: int
    stops: int
    airline: str
    flight_number: str
    price: Decimal | None = Field(description="Per person. Null if only the whole trip has a price")
    cabin_bag_kg: int | None = Field(description="Null means not known")
    checked_bag_kg: int | None = Field(description="0 means not included. Null means see checked_bags")
    checked_bags: int | None = Field(None, description="Number of bags included, when their weight is not known")
    checked_bag_fee: Decimal | None
    change_fee: Decimal | None = Field(description="Null means see changes_allowed and trade_offs")
    changes_allowed: bool | None = Field(description="Null means not known")
    refundable: bool | None = Field(description="Null means not known. A fee may apply")


class Option(BaseModel):
    itinerary_id: str
    outbound: Flight
    inbound: Flight | None
    price_per_person: Decimal
    total_price: Decimal
    currency: str
    is_sample: bool = Field(description="True means the price is not real")
    converted_from: str | None = Field(None, description="The supplier's total price, if converted to this currency")
    saving: Decimal = Field(Decimal(0), description="Total saved against the cheapest exact match")
    trade_offs: list[str] = []


class FareResults(BaseModel):
    options: list[Option] = Field(description="Cheapest first")
    exact_match: Option | None = Field(description="Cheapest on the airports and dates asked for")
    fastest: Option | None
    closest_dates: list[date] = Field([], description="When nothing matched, nearest departure dates with fares")
    coverage: str | None = Field(None, description="What was searched, when it was not everything asked for")
    notice: str = FARE_NOTICE


class DatePrice(BaseModel):
    depart_date: date
    return_date: date | None
    price_per_person: Decimal
    itinerary_id: str


class DateResults(BaseModel):
    dates: list[DatePrice] = Field(description="Cheapest first")
    typical_price: Decimal | None = Field(description="Median of the daily lowest prices that month")
    currency: str | None
    is_sample: bool = Field(description="True means the prices are not real")
    coverage: str | None = Field(None, description="What was searched, when it was not the whole month")
    notice: str = FARE_NOTICE


class NearbyAirport(BaseModel):
    iata: str
    name: str
    city: str
    distance_km: int


class PolicyAnswer(BaseModel):
    found: bool = Field(description="If false, do not guess. Offer a human agent")
    answers: list[dict[str, str]]


class BookingReceipt(BaseModel):
    reference: str
    itinerary: Option
    status: str = "waiting for a human agent"
    confirmed: bool = False
    notice: str = "This is a request, not a confirmed booking. " + FARE_NOTICE


class HandoffReceipt(BaseModel):
    reference: str
    needs_contact: bool = Field(description="True if nobody can call back until the traveler gives a contact")
