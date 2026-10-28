"""
Static registry of system-provided templates for the Template Library.
These are not stored in the database to prevent polluting tenant data.
When a user "adds" one to their workspace, a copy is inserted into the DB.

Schemas use the field-builder format (core/field_spec.py, ADR 016) with roles set, so later
features (checks, exports) understand them. Copies already in a workspace keep whatever
format they were added with.
"""

from typing import Any, Dict


def _f(type_: str, description: str | None = None, *, required: bool = False, role: str | None = None,
       items: dict[str, Any] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": type_}
    if description:
        spec["description"] = description
    if required:
        spec["required"] = True
    if role:
        spec["role"] = role
    if items:
        spec["items"] = items
    return spec


_LINE_ITEMS = _f("list", "One row per product or service line", role="line_items", items={
    "description": _f("text"),
    "quantity": _f("number"),
    "unit_price": _f("money"),
    "amount": _f("money", "Line total"),
})

LIBRARY_TEMPLATES: list[Dict[str, Any]] = [
    {
        "slug": "standard-invoice",
        "name": "Standard Invoice",
        "description": "Bills and invoices from suppliers: vendor, number, dates, tax and line items.",
        "schema": {
            "document_type": _f("text", "invoice, credit_note or proforma", role="document_type"),
            "vendor_name": _f("text", "Company that issued the invoice", required=True, role="vendor_name"),
            "vendor_tax_id": _f("text", "Seller's tax registration number (GSTIN, VAT, EIN)"),
            "invoice_number": _f("text", required=True, role="document_number"),
            "invoice_date": _f("date", required=True, role="document_date"),
            "due_date": _f("date"),
            "currency": _f("text", "Currency code, e.g. INR, USD", role="currency"),
            "subtotal": _f("money", "Total before tax", role="subtotal"),
            "tax_amount": _f("money", "Total tax", role="tax"),
            "total_amount": _f("money", "Amount payable including tax", required=True, role="total"),
            "line_items": _LINE_ITEMS,
        },
    },
    {
        "slug": "credit-note",
        "name": "Credit Note",
        "description": "Credit notes and refunds issued by suppliers.",
        "schema": {
            "document_type": _f("text", "credit_note", role="document_type"),
            "vendor_name": _f("text", "Company that issued the credit note", required=True, role="vendor_name"),
            "credit_note_number": _f("text", required=True, role="document_number"),
            "credit_note_date": _f("date", required=True, role="document_date"),
            "original_invoice_number": _f("text", "Invoice this credit note refers to"),
            "currency": _f("text", "Currency code, e.g. INR, USD", role="currency"),
            "tax_amount": _f("money", "Tax credited", role="tax"),
            "total_amount": _f("money", "Total amount credited", required=True, role="total"),
            "reason": _f("text"),
            "line_items": _LINE_ITEMS,
        },
    },
    {
        "slug": "expense-receipt",
        "name": "Expense Receipt",
        "description": "Shop, restaurant and travel receipts for expense tracking.",
        "schema": {
            "merchant_name": _f("text", required=True, role="vendor_name"),
            "receipt_number": _f("text", role="document_number"),
            "date": _f("date", required=True, role="document_date"),
            "currency": _f("text", "Currency code, e.g. INR, USD", role="currency"),
            "tax_amount": _f("money", role="tax"),
            "total_amount": _f("money", "Amount paid", required=True, role="total"),
            "payment_method": _f("text", "cash, card, UPI, ..."),
            "category": _f("text", "e.g. travel, meals, office supplies"),
        },
    },
    {
        "slug": "bank-statement",
        "name": "Bank Statement",
        "description": "Account statements: account details, balances and every transaction.",
        "schema": {
            "bank_name": _f("text", required=True, role="vendor_name"),
            "account_holder": _f("text"),
            "account_number": _f("text", "Last 4 digits are enough if masked", role="document_number"),
            "statement_start_date": _f("date"),
            "statement_end_date": _f("date", role="document_date"),
            "currency": _f("text", role="currency"),
            "opening_balance": _f("money"),
            "closing_balance": _f("money"),
            "transactions": _f("list", "Every transaction line", role="line_items", items={
                "date": _f("date"),
                "description": _f("text"),
                "reference": _f("text", "Cheque or reference number"),
                "debit": _f("money", "Money out"),
                "credit": _f("money", "Money in"),
                "balance": _f("money"),
            }),
        },
    },
    {
        "slug": "purchase-order",
        "name": "Purchase Order",
        "description": "Customer purchase orders: buyer, PO number, delivery details and items ordered.",
        "schema": {
            "buyer_name": _f("text", "Company placing the order", required=True, role="vendor_name"),
            "po_number": _f("text", required=True, role="document_number"),
            "po_date": _f("date", role="document_date"),
            "delivery_date": _f("date", "Requested delivery date"),
            "ship_to_address": _f("text"),
            "currency": _f("text", role="currency"),
            "total_amount": _f("money", role="total"),
            "line_items": _f("list", "One row per item ordered", role="line_items", items={
                "item_code": _f("text", "SKU or product code"),
                "description": _f("text"),
                "quantity": _f("number"),
                "unit_price": _f("money"),
                "amount": _f("money", "Line total"),
            }),
        },
    },
    {
        "slug": "utility-bill",
        "name": "Utility Bill",
        "description": "Electricity, water, phone and internet bills.",
        "schema": {
            "provider_name": _f("text", required=True, role="vendor_name"),
            "account_number": _f("text", "Customer or consumer number"),
            "bill_number": _f("text", role="document_number"),
            "bill_date": _f("date", role="document_date"),
            "due_date": _f("date"),
            "billing_period": _f("text", "e.g. 01 Sep 2026 - 30 Sep 2026"),
            "currency": _f("text", role="currency"),
            "tax_amount": _f("money", role="tax"),
            "total_amount": _f("money", "Amount due", required=True, role="total"),
        },
    },
    {
        "slug": "resume-cv",
        "name": "Resume / CV",
        "description": "Extracts candidate details from resumes.",
        "schema": {
            "candidate_name": _f("text", required=True),
            "email": _f("text"),
            "phone": _f("text"),
            "years_of_experience": _f("number"),
            "skills": _f("text", "Comma-separated list of skills"),
            "education": _f("list", items={
                "degree": _f("text"),
                "institution": _f("text"),
                "year": _f("text"),
            }),
        },
    },
    {
        "slug": "business-card",
        "name": "Business Card",
        "description": "Extracts contact info from business cards.",
        "schema": {
            "person_name": _f("text", required=True),
            "company_name": _f("text"),
            "job_title": _f("text"),
            "email": _f("text"),
            "phone_number": _f("text"),
            "website": _f("text"),
        },
    },
]

def get_library_template(slug: str) -> Dict[str, Any] | None:
    for t in LIBRARY_TEMPLATES:
        if t["slug"] == slug:
            return t
    return None
