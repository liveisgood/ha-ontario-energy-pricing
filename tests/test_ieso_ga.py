"""Tests for IESO Global Adjustment client.

Tests the REAL API: ``async_get_current_rate`` (which uses
``async with session.get(...)``) and ``_parse_ga_xml``. The IESO GA feed
publishes ``FirstEstimateRate`` in $/MWh; the parser converts it to $/kWh
(divide by 1000). Historically ``FirstEstimateRate`` sits under a
``GAValues`` wrapper, with a direct-location fallback for older feeds.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ontario_energy_pricing.exceptions import IESOXMLParseError
from custom_components.ontario_energy_pricing.ieso_ga import IESOGlobalAdjustmentClient
from custom_components.ontario_energy_pricing.models import GlobalAdjustment


def _mock_session(xml_text: str) -> MagicMock:
    """Build a mock aiohttp session whose ``get()`` is an async context manager.

    The real client does ``async with self._session.get(url) as response:``,
    so the mock returned by ``get`` must support the async context manager
    protocol (``__aenter__``/``__aexit__``) and expose ``raise_for_status`` and
    ``text``.
    """
    mock_response = MagicMock()
    mock_response.text = AsyncMock(return_value=xml_text)
    mock_response.raise_for_status = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__aenter__ = AsyncMock(return_value=mock_response)
    mock_ctx.__aexit__ = AsyncMock(return_value=False)

    mock_session = MagicMock()
    mock_session.get = MagicMock(return_value=mock_ctx)
    return mock_session


# Real-ish feed: FirstEstimateRate under GAValues, value in $/MWh (60.0).
GA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <PublishInfo>
    <PublishDateTime>2026-04-01T00:00:00</PublishDateTime>
  </PublishInfo>
  <GlobalAdjustment>
    <TradeMonth>2026-04</TradeMonth>
    <GAValues>
      <FirstEstimateRate>60.0</FirstEstimateRate>
    </GAValues>
  </GlobalAdjustment>
</Document>"""

# Older feed layout: FirstEstimateRate directly under GlobalAdjustment.
GA_XML_DIRECT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <PublishInfo>
    <PublishDateTime>2026-04-01T00:00:00</PublishDateTime>
  </PublishInfo>
  <GlobalAdjustment>
    <TradeMonth>2026-04</TradeMonth>
    <FirstEstimateRate>60.0</FirstEstimateRate>
  </GlobalAdjustment>
</Document>"""


class TestIESOGlobalAdjustmentClient:
    """Test IESO Global Adjustment client."""

    @pytest.mark.asyncio
    async def test_async_get_current_rate_success(self) -> None:
        """Test successful GA fetch with GAValues wrapper."""
        client = IESOGlobalAdjustmentClient(session=_mock_session(GA_XML))
        result = await client.async_get_current_rate()

        assert isinstance(result, GlobalAdjustment)
        # 60.0 $/MWh / 1000 = 0.06 $/kWh
        assert result.rate == 0.06
        assert result.trade_month == "2026-04"
        assert result.last_updated.tzinfo is not None

    @pytest.mark.asyncio
    async def test_direct_layout_fallback(self) -> None:
        """Test fallback when FirstEstimateRate is directly under GlobalAdjustment."""
        client = IESOGlobalAdjustmentClient(session=_mock_session(GA_XML_DIRECT))
        result = await client.async_get_current_rate()

        assert result.rate == 0.06
        assert result.trade_month == "2026-04"

    @pytest.mark.asyncio
    async def test_rate_is_dollars_per_kwh(self) -> None:
        """Rate is returned in $/kWh (coordinator multiplies by 100 for ¢/kWh)."""
        client = IESOGlobalAdjustmentClient(session=_mock_session(GA_XML))
        result = await client.async_get_current_rate()

        # 60 $/MWh -> 0.06 $/kWh -> coordinator does 0.06 * 100 = 6.0 ¢/kWh
        assert result.rate == 0.06
        assert result.rate * 100 == 6.0

    @pytest.mark.asyncio
    async def test_invalid_xml(self) -> None:
        """Test handling of invalid XML."""
        client = IESOGlobalAdjustmentClient(session=_mock_session("<invalid>"))

        with pytest.raises(IESOXMLParseError) as exc_info:
            await client.async_get_current_rate()
        assert "Invalid XML" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_missing_trade_month(self) -> None:
        """Test XML missing TradeMonth element."""
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <GlobalAdjustment>
    <GAValues><FirstEstimateRate>60.0</FirstEstimateRate></GAValues>
  </GlobalAdjustment>
</Document>"""
        client = IESOGlobalAdjustmentClient(session=_mock_session(xml))

        with pytest.raises(IESOXMLParseError) as exc_info:
            await client.async_get_current_rate()
        assert "TradeMonth" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_missing_rate(self) -> None:
        """Test XML missing FirstEstimateRate element."""
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <GlobalAdjustment>
    <TradeMonth>2026-04</TradeMonth>
  </GlobalAdjustment>
</Document>"""
        client = IESOGlobalAdjustmentClient(session=_mock_session(xml))

        with pytest.raises(IESOXMLParseError) as exc_info:
            await client.async_get_current_rate()
        assert "FirstEstimateRate" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_invalid_rate_value(self) -> None:
        """Test XML with non-numeric rate value."""
        xml = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <GlobalAdjustment>
    <TradeMonth>2026-04</TradeMonth>
    <GAValues><FirstEstimateRate>invalid</FirstEstimateRate></GAValues>
  </GlobalAdjustment>
</Document>"""
        client = IESOGlobalAdjustmentClient(session=_mock_session(xml))

        with pytest.raises(IESOXMLParseError) as exc_info:
            await client.async_get_current_rate()
        assert "Invalid rate" in str(exc_info.value)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
