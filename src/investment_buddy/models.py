"""Pydantic models of the IG payloads observed in docs/ig_endpoints.md. Field names mirror IG's."""

import re
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, field_validator, model_validator

from investment_buddy import config

CURRENCY = config.get().general.currency


class Money(BaseModel):
    amount: Decimal
    currencyIsoCode: str

    @field_validator("currencyIsoCode")
    @classmethod
    def only_eur(cls, v: str) -> str:
        if v != CURRENCY:  # storing a foreign amount as euros would be silently wrong
            raise ValueError(f"unsupported currency {v!r}, only {CURRENCY} is handled")
        return v


class InstrumentData(BaseModel):
    id: str
    name: str
    tickerCode: str


class AssetInstrument(BaseModel):
    instrumentData: InstrumentData
    lastPrice: Money


class Asset(BaseModel):
    instrument: AssetInstrument
    size: Decimal
    currentValue: Money
    bookCost: Money
    averagePrice: Money
    totalProfitAndLossAmount: Money
    totalProfitAndLossRatio: Decimal  # a fraction (pnl / bookCost), not a percentage
    updatedAt: datetime


class Meta(BaseModel):
    pageNumber: int
    pageSize: int
    totalPages: int
    totalResults: int


class Summary(BaseModel):
    currentValue: Money
    totalProfitAndLossAmount: Money
    totalProfitAndLossRatio: Decimal


class AssetsPage(BaseModel):
    meta: Meta
    assets: list[Asset]
    summary: Summary

    @model_validator(mode="after")
    def tz_aware(self):
        if any(a.updatedAt.tzinfo is None for a in self.assets):
            raise ValueError("updatedAt without timezone")
        return self


class ValuePoint(BaseModel):
    pointInTime: date
    value: Decimal


class ValueHistory(BaseModel):
    currency: str
    totalValueSnapshots: list[ValuePoint]

    @field_validator("currency")
    @classmethod
    def only_eur(cls, v: str) -> str:
        if v != CURRENCY:
            raise ValueError(f"unsupported currency {v!r}, only {CURRENCY} is handled")
        return v


class Delta(BaseModel):
    amount: Decimal  # signed: credits positive, debits negative
    currency: str

    @field_validator("currency")
    @classmethod
    def only_eur(cls, v: str) -> str:
        if v != CURRENCY:
            raise ValueError(f"unsupported currency {v!r}, only {CURRENCY} is handled")
        return v


class LedgerInstrument(BaseModel):
    name: str


class Transaction(BaseModel):
    classification: str
    category: str
    referenceId: str
    bookingDate: datetime
    valueDate: datetime
    type: str
    delta: Delta
    instrument: LedgerInstrument | None = None


class TransactionsMeta(BaseModel):
    limit: int
    results: int
    resultsIncomplete: bool


class TransactionsPage(BaseModel):
    meta: TransactionsMeta
    transactions: list[Transaction]

    @model_validator(mode="after")
    def complete(self):
        # totals over a truncated ledger would be silently wrong
        if self.meta.resultsIncomplete or self.meta.results != len(self.transactions):
            raise ValueError("incomplete transactions capture")
        return self


class Order(BaseModel):
    """A filled order. IG gives no currency, no price and no fee field: cashAmount is always positive (also for a SELL)
    and is taken as euros, the account currency."""

    orderId: str
    createdAt: datetime
    status: str
    direction: str
    orderType: str
    instrumentId: str
    instrumentName: str
    size: Decimal
    cashAmount: Decimal
    limitPrice: Decimal | None = None  # LIMIT orders only

    @field_validator("status")
    @classmethod
    def filled(cls, v: str) -> str:
        if v != "FILLED":  # only filled orders were requested and observed
            raise ValueError(f"unexpected order status {v!r}")
        return v

    @field_validator("direction")
    @classmethod
    def known_direction(cls, v: str) -> str:
        if v not in ("BUY", "SELL"):
            raise ValueError(f"unexpected direction {v!r}")
        return v

    @model_validator(mode="after")
    def tz_aware(self):
        if self.createdAt.tzinfo is None:
            raise ValueError("createdAt without timezone")
        return self


class OrdersPage(BaseModel):
    meta: Meta
    orders: list[Order]


class InstrumentDetails(BaseModel):
    instrumentId: str
    name: str
    tickerCode: str
    instrumentType: str
    isin: str
    tradingViewSymbol: str

    @field_validator("isin")
    @classmethod
    def isin_format(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", v):
            raise ValueError("not an ISIN")
        return v
