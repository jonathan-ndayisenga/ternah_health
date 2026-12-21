from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import Hospital, User

from .models import Invoice, Patient, Payment, Service, Visit, VisitService


class InvoiceFlowTests(TestCase):
    def setUp(self):
        self.hospital = Hospital.objects.create(
            name="Invoice Test Hospital",
            subdomain="invoice-test",
            report_code="ITH",
            is_active=True,
        )
        self.user = User.objects.create_user(
            username="invoice-reception",
            password="Correct-pass-123",
            role=User.ROLE_RECEPTIONIST,
            hospital=self.hospital,
        )
        self.patient = Patient.objects.create(
            hospital=self.hospital,
            name="Invoice Patient",
            age="30YRS",
            sex="F",
        )
        self.service = Service.objects.create(
            hospital=self.hospital,
            name="Invoice Consultation",
            category=Service.CATEGORY_CONSULTATION,
            price=Decimal("30000"),
        )
        self.visit = Visit.objects.create(
            hospital=self.hospital,
            patient=self.patient,
            created_by=self.user,
            status=Visit.STATUS_READY_FOR_BILLING,
            total_amount=Decimal("30000"),
        )
        VisitService.objects.create(
            visit=self.visit,
            service=self.service,
            price_at_time=Decimal("30000"),
            is_approved=True,
        )
        self.client.force_login(self.user)

    def test_opening_bill_issues_invoice_without_receipt(self):
        response = self.client.get(reverse("invoice_detail", args=[self.visit.pk]))

        self.assertEqual(response.status_code, 200)
        invoice = Invoice.objects.get(visit=self.visit)
        self.assertEqual(invoice.invoice_number, f"INV-ITH-{self.visit.pk:06d}")
        self.assertEqual(invoice.status, Invoice.STATUS_ISSUED)
        self.assertEqual(Payment.objects.filter(visit=self.visit).count(), 0)
        self.assertContains(response, invoice.invoice_number)

        print_response = self.client.get(reverse("print_invoice", args=[self.visit.pk]))
        self.assertEqual(print_response.status_code, 200)
        self.assertContains(print_response, "Print / Save as PDF")
        self.assertContains(print_response, invoice.invoice_number)

    def test_payment_settles_invoice_and_creates_receipt_link(self):
        self.client.get(reverse("invoice_detail", args=[self.visit.pk]))
        response = self.client.post(
            reverse("complete_visit", args=[self.visit.pk]),
            {
                "amount_paid": "30000",
                "payment_mode": Payment.MODE_CASH,
                "payment_notes": "Invoice flow test",
                "whatsapp_number": "",
                "payment_token": "invoice-flow-test-token",
            },
        )

        self.assertEqual(response.status_code, 302)
        payment = Payment.objects.get(visit=self.visit)
        invoice = Invoice.objects.get(visit=self.visit)
        self.assertEqual(payment.invoice_id, invoice.pk)
        self.assertEqual(invoice.status, Invoice.STATUS_PAID)
        self.assertEqual(invoice.balance_due, Decimal("0"))
        self.assertEqual(self.visit.__class__.objects.get(pk=self.visit.pk).status, Visit.STATUS_COMPLETED)

        receipt_response = self.client.get(reverse("print_payment_receipt", args=[payment.pk]))
        self.assertEqual(receipt_response.status_code, 200)
        self.assertContains(receipt_response, invoice.invoice_number)
        self.assertContains(receipt_response, payment.receipt_number)
