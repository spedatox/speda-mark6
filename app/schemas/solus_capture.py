"""Facts Sentinel supplies; posting sides, totals, dates and keys are server-owned."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Capture(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_id: int | None = Field(default=None, gt=0)
    attachment_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    quote: str | None = Field(default=None, max_length=12000)
    quote_start: int | None = Field(default=None, ge=0)
    book: str | None = Field(default=None, max_length=120)
    kind: Literal['expense','income','transfer','card_purchase','card_payment','bill','invoice','bill_payment','invoice_payment','loan_disbursement','refund']
    amount: str | int | float
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    date_phrase: str | None = Field(default=None, max_length=64, description=(
        'When it happened, as YYYY-MM-DD. Resolve wording like yesterday, dün or 2 gün önce yourself, '
        'counting from when the source message was written, not from now.'))
    due_date_phrase: str | None = Field(default=None, max_length=64, description=(
        'When it is due, as YYYY-MM-DD, resolved the same way. Omit when there is no due date.'))
    document_number: str | None = Field(default=None, min_length=1, max_length=200)
    from_account: str | None = Field(default=None, max_length=120)
    to_account: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    counterparty: str | None = Field(default=None, min_length=1, max_length=200, description=(
        'Who the money came from or went to: the person or merchant by name, as printed or as the owner named them. '
        'Supply it whenever known; it makes the transaction findable by that name later.'))
    installments: int = Field(default=1, ge=1, le=600, description=(
        'Number of installments the owner stated (3 taksit, six installments, 6 ay taksitle); 1 when paid at once.'))
    statement_date: str | None = Field(default=None, max_length=10, description=(
        'For a line read from a card statement: that statement\'s date (YYYY-MM-DD), so the line is billed on the '
        'statement it was printed on even when it is dated before the previous closing day.'))
    first_installment: str | None = Field(default=None, max_length=32, description=(
        'For a purchase in installments whose first installment differs from the others (the bank put the '
        'rounding on it): the first installment amount as printed, e.g. 618,60 of 1.237,15 in 2.'))
    per_installment: bool = Field(default=False, description=(
        'True when the amount is for each installment (100 TRY each, aylık 500, her taksit), so the total is '
        'amount times installments; false when it is the full price.'))

    @model_validator(mode='after')
    def one_source(self):
        if self.source_id and self.attachment_id: raise ValueError('Use one original message or attachment source.')
        return self
