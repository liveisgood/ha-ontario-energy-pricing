"""Tests for Shadow Prices client - congestion costs from IESO."""

import logging
from unittest.mock import MagicMock

import aiohttp
import pytest

logging.basicConfig(level=logging.DEBUG)

from custom_components.ontario_energy_pricing.exceptions import (
    IESOPredispatchError,
)
from custom_components.ontario_energy_pricing.ieso_shadow_prices import (
    IESOConstraintShadowPrice,
    IESOHourlyShadowPrice,
    IESOShadowPricesClient,
    IESOShadowPricesData,
)

# Sample XML from IESO RealtimeConstrShadowPrices feed
SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.ieso.ca/schema https://reports-public.ieso.ca/docrefs/schema/RealtimeConstrShadowPrices_r1.xsd">
<DocHeader>
<DocTitle>Real-Time Constraints Shadow Prices Report</DocTitle>
<DocRevision>1</DocRevision>
<DocConfidentiality>
<DocConfClass>PUB</DocConfClass>
</DocConfidentiality>
<CreatedAt>2026-06-14T08:01:25</CreatedAt>
</DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>BASE CASE                      0 NW.O.T21_R.V12N_D</ConstraintName>
<DeliveryHour>24</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval>
<ShadowPrice>-8.38</ShadowPrice>
<Interval>2</Interval>
<ShadowPrice>-10.52</ShadowPrice>
<Interval>3</Interval>
<ShadowPrice>-11.08</ShadowPrice>
<Interval>4</Interval>
<ShadowPrice>-10.68</ShadowPrice>
<Interval>5</Interval>
<ShadowPrice>-9.77</ShadowPrice>
<Interval>6</Interval>
<ShadowPrice>-8.92</ShadowPrice>
<Interval>7</Interval>
<ShadowPrice>-8.25</ShadowPrice>
<Interval>8</Interval>
<ShadowPrice>-7.52</ShadowPrice>
<Interval>9</Interval>
<ShadowPrice>-6.85</ShadowPrice>
<Interval>10</Interval>
<ShadowPrice>-6.22</ShadowPrice>
<Interval>11</Interval>
<ShadowPrice>-5.63</ShadowPrice>
<Interval>12</Interval>
<ShadowPrice>0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>"""

# Multi-constraint XML
MULTI_CONSTRAINT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:schemaLocation="http://www.ieso.ca/schema https://reports-public.ieso.ca/docrefs/schema/RealtimeConstrShadowPrices_r1.xsd">
<DocHeader>
<DocTitle>Real-Time Constraints Shadow Prices Report</DocTitle>
<DocRevision>1</DocRevision>
<DocConfidentiality>
<DocConfClass>PUB</DocConfClass>
</DocConfidentiality>
<CreatedAt>2026-06-14T08:01:25</CreatedAt>
</DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>NORTHWEST_IMPORT_LIMIT</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval>
<ShadowPrice>25.5</ShadowPrice>
<Interval>2</Interval>
<ShadowPrice>30.0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
<HourlyPrice>
<ConstraintName>SOUTHWEST_EXPORT_LIMIT</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval>
<ShadowPrice>0</ShadowPrice>
<Interval>2</Interval>
<ShadowPrice>0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>"""


def test_import_works():
    """Verify the module can be imported."""
    assert IESOShadowPricesClient is not None
    assert IESOShadowPricesData is not None
    assert IESOConstraintShadowPrice is not None
    assert IESOHourlyShadowPrice is not None


# --- Client Tests ---


@pytest.fixture
def client():
    """Create a client with mocked session."""
    return IESOShadowPricesClient(MagicMock())


# --- Parsing Tests ---


def test_parse_shadow_prices_xml(client):
    """Test parsing shadow prices XML with multiple constraints."""
    data = client._parse_xml(SAMPLE_XML)

    assert data is not None
    assert data.delivery_date == "2026-06-08"
    assert len(data.constraints) >= 1

    constraint = data.constraints["BASE CASE 0 NW.O.T21_R.V12N_D"]
    assert constraint is not None
    assert len(constraint.hourly_prices) >= 1

    hour_24 = constraint.hourly_prices.get(24)
    assert hour_24 is not None
    assert len(hour_24.intervals) == 12

    assert hour_24.intervals.get(1) == -8.38
    assert hour_24.intervals.get(4) == -10.68
    assert hour_24.intervals.get(12) == 0


def test_shadow_price_zone_specific():
    """Test getting shadow prices for specific zones."""
    client = IESOShadowPricesClient(MagicMock())
    data = client._parse_xml(MULTI_CONSTRAINT_XML)

    assert "NORTHWEST_IMPORT_LIMIT" in data.constraints
    assert "SOUTHWEST_EXPORT_LIMIT" in data.constraints

    nw_constraint = data.constraints["NORTHWEST_IMPORT_LIMIT"]
    hour_15 = nw_constraint.hourly_prices.get(15)
    assert hour_15 is not None
    assert hour_15.intervals.get(1) == 25.5
    assert hour_15.intervals.get(2) == 30.0

    sw_constraint = data.constraints["SOUTHWEST_EXPORT_LIMIT"]
    hour_15_sw = sw_constraint.hourly_prices.get(15)
    assert hour_15_sw is not None
    assert hour_15_sw.intervals.get(1) == 0


def test_get_max_shadow_price():
    """Test getting maximum shadow price across all constraints."""
    client = IESOShadowPricesClient(MagicMock())
    data = client._parse_xml("""<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>CONSTRAINT_A</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>10.0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
<HourlyPrice>
<ConstraintName>CONSTRAINT_B</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>50.0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>""")

    max_price = data.get_max_shadow_price(15)
    assert max_price == 50.0


def test_shadow_price_current_hour():
    """Test getting shadow price for a specific delivery hour."""
    client = IESOShadowPricesClient(MagicMock())
    data = client._parse_xml("""<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T15:30:00</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-14</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>TEST_CONSTRAINT</ConstraintName>
<DeliveryHour>16</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>25.0</ShadowPrice>
<Interval>2</Interval><ShadowPrice>30.0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>""")

    # Test getting shadow price for hour 16
    current_hour_price = data.get_max_shadow_price(16)
    assert current_hour_price == 30.0  # Last interval of current hour


def test_negative_shadow_prices():
    """Test handling of negative shadow prices (counter-flow relief)."""
    client = IESOShadowPricesClient(MagicMock())
    data = client._parse_xml("""<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>TEST_CONSTRAINT</ConstraintName>
<DeliveryHour>24</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>-1.08</ShadowPrice>
<Interval>2</Interval><ShadowPrice>-5.77</ShadowPrice>
<Interval>3</Interval><ShadowPrice>0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>""")

    constraint = data.constraints["TEST_CONSTRAINT"]
    hour_24 = constraint.hourly_prices[24]

    assert hour_24.intervals[1] == -1.08
    assert hour_24.intervals[2] == -5.77
    assert hour_24.intervals[3] == 0


def test_empty_shadow_prices():
    """Test handling of empty/missing shadow prices."""
    client = IESOShadowPricesClient(MagicMock())
    data = client._parse_xml("""<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>EMPTY_CONSTRAINT</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice></ShadowPrice>
<Interval>2</Interval><ShadowPrice></ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>""")

    constraint = data.constraints["EMPTY_CONSTRAINT"]
    hour_15 = constraint.hourly_prices[15]

    # Empty ShadowPrice text is missing data: the structure survives
    # so consumers can inspect it, but no value may ever be invented.
    assert hour_15.intervals == {}
    assert hour_15.get_interval(1) is None
    assert hour_15.get_interval(2) is None


def test_dead_current_hour_helper_removed():
    """The naive-wall-clock get_current_hour_shadow_price dead code is gone."""
    assert not hasattr(IESOShadowPricesData, "get_current_hour_shadow_price")


class TestUnavailableFeeds:
    """Malformed/empty shadow-price feeds raise instead of faking zeros."""

    def _client(self):
        return IESOShadowPricesClient(MagicMock())

    def test_payload_without_constraints_is_unavailable(self):
        """Header-only and all-malformed payloads are unavailable feeds."""
        header_only = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
</DocBody></Document>"""
        with pytest.raises(IESOPredispatchError, match="no constraint"):
            self._client()._parse_xml(header_only)

        malformed_blocks = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>GOOD_NAME</ConstraintName>
<DeliveryHour>99</DeliveryHour>
</HourlyPrice>
<HourlyPrice>
<DeliveryHour>15</DeliveryHour>
</HourlyPrice>
</DocBody></Document>"""
        with pytest.raises(IESOPredispatchError, match="no constraint"):
            self._client()._parse_xml(malformed_blocks)

    def test_malformed_created_at_raises_typed_error(self):
        """A non-ISO CreatedAt is wrapped, never a raw ValueError."""
        doc = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>not-a-time</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>C</ConstraintName>
<DeliveryHour>15</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>1.0</ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>"""
        with pytest.raises(IESOPredispatchError, match="CreatedAt"):
            self._client()._parse_xml(doc)

    def test_missing_required_elements_raise(self):
        """Missing CreatedAt/DELIVERYDATE stay hard failures."""
        doc = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader></DocHeader>
<DocBody></DocBody></Document>"""
        with pytest.raises(IESOPredispatchError, match="Required XML elements"):
            self._client()._parse_xml(doc)

    def test_invalid_xml_raises(self):
        with pytest.raises(IESOPredispatchError, match="Invalid XML"):
            self._client()._parse_xml("<broken>")


class TestAggregationSemantics:
    """Missing shadow-price data reports None, never a plausible 0."""

    def test_unknown_hour_reports_none(self):
        """An hour no constraint covers has no maximum: None."""
        client = IESOShadowPricesClient(MagicMock())
        data = client._parse_xml(MULTI_CONSTRAINT_XML)

        assert data.get_max_shadow_price(15) == 30.0
        assert data.get_max_shadow_price(9) is None

    def test_empty_hour_aggregates_report_none(self):
        """An interval-less hour aggregates to None, not 0.0."""
        hour = IESOHourlyShadowPrice(hour=5)

        assert hour.max_price() is None
        assert hour.avg_price() is None
        assert hour.get_interval(1) is None

    def test_hour_without_intervals_not_committed_when_all_prices_blank(self):
        """Blank prices leave the hour empty but present (structure kept)."""
        client = IESOShadowPricesClient(MagicMock())
        data = client._parse_xml(
            """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeConstrShadowPrices" xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>
<DocBody>
<DELIVERYDATE>2026-06-08</DELIVERYDATE>
<HourlyPrice>
<ConstraintName>BLENK</ConstraintName>
<DeliveryHour>3</DeliveryHour>
<IntervalShadowPrices>
<Interval>1</Interval><ShadowPrice>   </ShadowPrice>
</IntervalShadowPrices>
</HourlyPrice>
</DocBody></Document>"""
        )

        hour = data.constraints["BLENK"].hourly_prices[3]
        assert hour.intervals == {}
        assert data.get_max_shadow_price(3) is None


class FakeResponse:
    """Minimal aiohttp response async context manager."""

    def __init__(self, text: str) -> None:
        self._text = text
        self.status = 200
        self.headers: dict = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        return self._text


class FakeSession:
    """Session whose get() pops recorded outcomes in order."""

    def __init__(self, outcomes: list) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def get(self, url: str, **kwargs):
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class TestShadowFetch:
    """Async fetch behavior through the shared HTTP helper."""

    @pytest.mark.asyncio
    async def test_fetch_success_parses_feed(self):
        session = FakeSession([FakeResponse(SAMPLE_XML)])
        client = IESOShadowPricesClient(session=session)  # type: ignore[arg-type]

        data = await client.fetch()

        assert data.delivery_date == "2026-06-08"
        assert len(data.constraints) >= 1
        assert session.calls == 1

    @pytest.mark.asyncio
    async def test_fetch_failure_wrapped_with_detail(self):
        """Transport errors become IESOPredispatchError with class detail."""
        err = aiohttp.ClientResponseError(MagicMock(), (), status=404, message="Nope")
        session = FakeSession([err])
        client = IESOShadowPricesClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError) as exc_info:
            await client.fetch()

        assert "Failed to fetch shadow prices" in str(exc_info.value)
        assert "ClientResponseError" in str(exc_info.value)
        assert session.calls == 1  # 4xx is permanent: never retried


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
