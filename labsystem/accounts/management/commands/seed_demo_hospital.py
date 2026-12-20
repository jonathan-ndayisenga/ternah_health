from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Hospital, HospitalModuleSubscription, Module, User
from admin_dashboard.models import Expense, InventoryItem
from doctor.models import Consultation, VisitOutcome
from finance.accounts_seed import provision_chart_of_accounts
from reception.models import Patient, Payment, QueueEntry, Service, Triage, Visit, VisitService


DEMO_SUBDOMAIN = "demo"
DEMO_MARKER = "DEMO_SEED"


class Command(BaseCommand):
    help = "Create or refresh the Demo Hospital tenant and its sample healthcare records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm-demo",
            action="store_true",
            help="Required safety acknowledgement, especially on production databases.",
        )
        parser.add_argument(
            "--password",
            required=True,
            help="Password assigned to all demo users. Do not reuse a real password.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not options["confirm_demo"]:
            raise CommandError("Refusing to seed data without --confirm-demo.")
        if len(options["password"]) < 8:
            raise CommandError("The demo password must be at least 8 characters long.")

        today = timezone.localdate()
        hospital, _ = Hospital.objects.update_or_create(
            subdomain=DEMO_SUBDOMAIN,
            defaults={
                "name": "Demo Hospital",
                "location": "Demo Street",
                "city": "Kampala",
                "phone_number": "+256700000000",
                "email": "demo@ternahworks.com",
                "tagline": "Ternah Health demonstration tenant",
                "report_code": "DEMO",
                "is_active": True,
                "subscription_end_date": today + timedelta(days=365),
            },
        )

        modules = self._seed_modules(hospital)
        users = self._seed_users(hospital, options["password"])
        provision_chart_of_accounts(hospital)
        services = self._seed_services(hospital)
        self._seed_inventory(hospital)
        patients = self._seed_patients(hospital)
        visits = self._seed_visits(hospital, patients, users, services)
        self._seed_finance(hospital, users["accountant"], today)

        self.stdout.write(self.style.SUCCESS("Demo Hospital is ready."))
        self.stdout.write(f"Hospital: {hospital.name} (subdomain: {hospital.subdomain})")
        self.stdout.write(f"Admin login: {users['admin'].username}")
        self.stdout.write(f"Demo users: {', '.join(user.username for user in users.values())}")
        self.stdout.write(
            f"Created or refreshed {len(modules)} modules, {len(patients)} patients, "
            f"{len(visits)} visits, {len(services)} services, and finance records."
        )

    def _seed_modules(self, hospital):
        specs = (
            ("reception", "Reception"),
            ("doctor", "Doctor"),
            ("nurse", "Nursing"),
            ("lab", "Laboratory"),
            ("inventory", "Inventory"),
            ("finance", "Finance"),
            ("sonographer", "Sonography"),
        )
        modules = []
        for code, name in specs:
            module, _ = Module.objects.get_or_create(code=code, defaults={"name": name, "is_active": True})
            HospitalModuleSubscription.objects.update_or_create(
                hospital=hospital,
                module=module,
                defaults={"is_active": True},
            )
            modules.append(module)
        return modules

    def _seed_users(self, hospital, password):
        specs = {
            "admin": ("demo_admin", "Demo", "Administrator", User.ROLE_HOSPITAL_ADMIN),
            "receptionist": ("demo_reception", "Demo", "Reception", User.ROLE_RECEPTIONIST),
            "doctor": ("demo_doctor", "Demo", "Doctor", User.ROLE_DOCTOR),
            "nurse": ("demo_nurse", "Demo", "Nurse", User.ROLE_NURSE),
            "lab": ("demo_lab", "Demo", "Laboratory", User.ROLE_LAB_ATTENDANT),
            "accountant": ("demo_accountant", "Demo", "Accountant", User.ROLE_ACCOUNTANT),
            "sonographer": ("demo_sonographer", "Demo", "Sonographer", User.ROLE_SONOGRAPHER),
        }
        users = {}
        for key, (username, first_name, last_name, role) in specs.items():
            user, created = User.objects.get_or_create(username=username)
            user.first_name = first_name
            user.last_name = last_name
            user.email = f"{username}@ternahworks.com"
            user.role = role
            user.hospital = hospital
            user.is_active = True
            user.set_password(password)
            user.save()
            users[key] = user
        return users

    def _seed_services(self, hospital):
        specs = (
            ("General Consultation", Service.CATEGORY_CONSULTATION, Decimal("30000")),
            ("Laboratory Panel", Service.CATEGORY_LAB, Decimal("25000")),
            ("Triage", Service.CATEGORY_TRIAGE, Decimal("10000")),
            ("Ultrasound Scan", Service.CATEGORY_SCAN, Decimal("50000")),
            ("Minor Procedure", Service.CATEGORY_PROCEDURE, Decimal("40000")),
        )
        services = {}
        for name, category, price in specs:
            service, _ = Service.objects.update_or_create(
                hospital=hospital,
                name=name,
                defaults={"category": category, "price": price, "is_active": True},
            )
            services[name] = service
        return services

    def _seed_inventory(self, hospital):
        InventoryItem.objects.update_or_create(
            hospital=hospital,
            name="Demo Paracetamol 500mg",
            defaults={
                "category": InventoryItem.CATEGORY_DRUG,
                "quantity": 100,
                "current_quantity": Decimal("100"),
                "unit_price": Decimal("500"),
                "unit_cost": Decimal("300"),
                "selling_price": Decimal("500"),
                "unit": "tablet",
                "base_unit": "tablet",
                "units_per_pack": Decimal("1"),
                "strength_mg_per_unit": Decimal("500"),
                "reorder_level": Decimal("10"),
                "is_active": True,
            },
        )

    def _seed_patients(self, hospital):
        specs = (
            ("Amina Nakato", "F", "28YRS", "0700000001", "1998-04-12"),
            ("Brian Okello", "M", "41YRS", "0700000002", "1985-02-20"),
            ("Catherine Achieng", "F", "35YRS", "0700000003", "1991-08-09"),
            ("Daniel Kato", "M", "9YRS", "0700000004", "2017-06-30"),
            ("Esther Namusoke", "F", "63YRS", "0700000005", "1963-01-15"),
        )
        patients = {}
        for name, sex, age, contact, birth_date in specs:
            patient, _ = Patient.objects.update_or_create(
                hospital=hospital,
                name=name,
                defaults={
                    "sex": sex,
                    "age": age,
                    "date_of_birth": date.fromisoformat(birth_date),
                    "registration_date": timezone.localdate(),
                    "contact": contact,
                    "address": "Demo Hospital catchment area",
                    "next_of_kin": "Demo Contact",
                    "next_of_kin_contact": contact,
                },
            )
            patients[name] = patient
        return patients

    def _seed_visits(self, hospital, patients, users, services):
        specs = (
            ("Amina Nakato", "completed", ("General Consultation", "Triage", "Laboratory Panel"), VisitOutcome.DISCHARGED, True),
            ("Brian Okello", "ready_for_billing", ("General Consultation", "Minor Procedure"), VisitOutcome.REVIEW, False),
            ("Catherine Achieng", "in_progress", ("General Consultation", "Triage"), VisitOutcome.ONGOING, False),
            ("Daniel Kato", "completed", ("General Consultation", "Ultrasound Scan"), VisitOutcome.REFERRED, True),
            ("Esther Namusoke", "completed", ("General Consultation",), VisitOutcome.ADMITTED, True),
        )
        visits = []
        for index, (patient_name, status, service_names, outcome, paid) in enumerate(specs, start=1):
            patient = patients[patient_name]
            marker = f"{DEMO_MARKER}: visit {index}"
            visit = Visit.objects.filter(hospital=hospital, patient=patient, notes=marker).first()
            if visit is None:
                visit = Visit.objects.create(
                    hospital=hospital,
                    patient=patient,
                    created_by=users["receptionist"],
                    notes=marker,
                    status=status,
                    visit_type=Visit.TYPE_NORMAL,
                    weight_kg=Decimal("62.5") if index == 1 else Decimal("70.0"),
                )
            else:
                visit.created_by = users["receptionist"]
                visit.status = status
                visit.notes = marker
                visit.save(update_fields=["created_by", "status", "notes", "weight_kg"])

            total = Decimal("0")
            for service_name in service_names:
                service = services[service_name]
                line, _ = VisitService.objects.update_or_create(
                    visit=visit,
                    service=service,
                    defaults={
                        "price_at_time": service.price,
                        "is_approved": True,
                        "performed": status == Visit.STATUS_COMPLETED,
                        "requested_by_type": VisitService.REQUESTED_BY_INTERNAL_DOCTOR,
                        "requested_by_user": users["doctor"],
                    },
                )
                total += line.price_at_time

            visit.total_amount = total
            visit.save(update_fields=["total_amount"])

            Consultation.objects.update_or_create(
                visit=visit,
                defaults={
                    "created_by": users["doctor"],
                    "vitals": {"bp": "120/80", "pulse": 76, "temperature": 36.7},
                    "signs_symptoms": "Demo patient reports routine symptoms for demonstration.",
                    "diagnosis": "Demo clinical assessment",
                    "treatment": "Demo treatment plan and patient education.",
                    "outcome": outcome,
                    "outcome_notes": "Demo referral/admission note." if outcome != VisitOutcome.DISCHARGED else "",
                    "follow_up_date": timezone.localdate() + timedelta(days=14),
                },
            )
            Triage.objects.update_or_create(
                visit=visit,
                defaults={
                    "weight_kg": visit.weight_kg,
                    "bp_systolic": 120,
                    "bp_diastolic": 80,
                    "pulse": 76,
                    "respiratory_rate": 18,
                    "temperature_celsius": Decimal("36.7"),
                    "oxygen_saturation": 98,
                    "recorded_by": users["nurse"],
                    "updated_by": users["nurse"],
                },
            )
            queue_type = QueueEntry.TYPE_DOCTOR if status == Visit.STATUS_IN_PROGRESS else QueueEntry.TYPE_RECEPTION
            QueueEntry.objects.update_or_create(
                visit=visit,
                hospital=hospital,
                queue_type=queue_type,
                defaults={
                    "processed": status == Visit.STATUS_COMPLETED,
                    "requested_by": users["receptionist"],
                    "reason": "Demo patient workflow",
                },
            )

            payment_marker = f"{DEMO_MARKER}: payment {index}"
            if paid:
                Payment.objects.update_or_create(
                    visit=visit,
                    notes=payment_marker,
                    defaults={
                        "amount": total,
                        "amount_paid": total,
                        "mode": Payment.MODE_CASH,
                        "recorded_by": users["accountant"],
                    },
                )
            elif index == 2:
                partial = min(total, Decimal("20000"))
                Payment.objects.update_or_create(
                    visit=visit,
                    notes=payment_marker,
                    defaults={
                        "amount": partial,
                        "amount_paid": partial,
                        "mode": Payment.MODE_CASH,
                        "recorded_by": users["accountant"],
                    },
                )
            visits.append(visit)
        return visits

    def _seed_finance(self, hospital, accountant, today):
        Expense.objects.update_or_create(
            hospital=hospital,
            description=f"{DEMO_MARKER}: Utilities",
            defaults={
                "amount": Decimal("85000"),
                "category": Expense.CATEGORY_UTILITIES,
                "source": Expense.SOURCE_CASH_DRAWER,
                "date": today,
                "notes": "Demo operating expense for dashboard and ledger demonstrations.",
            },
        )
