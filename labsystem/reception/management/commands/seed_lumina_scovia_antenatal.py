"""Seed the supplied historical antenatal record for Lumina Medical Services.

This command is deliberately hospital-scoped and idempotent. It creates only
the clinical history supplied by the operator; it does not invent the missing
October CBC or any payment amount. Run with --dry-run first on the server.
"""

from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import Hospital, User
from admin_dashboard.models import InventoryItem
from doctor.models import Consultation, Prescription, VisitOutcome
from lab.models import (
    DefinedOption,
    LabOrder,
    LabResult,
    LabTest,
    OrderStage,
    Parameter,
    ResultType,
    ResultValue,
    ServiceCategory,
    Sex,
    SpecimenType,
    ValueType,
)
from lab.services_next import clone_lab_test
from nurse.models import ScanReport
from reception.models import Invoice, PackageEnrollment, Patient, Service, Visit, VisitService
from reception.workflow import ensure_package_enrollment


SEED_MARKER = "Seeded from Scovia historical antenatal source records."
PATIENT_NAME = "MUTONI SCOVIA"

CBC_22_SEP = {
    "WBC": "3.6", "Lymph#": "1.7", "Mid#": "0.1", "Gran#": "1.8",
    "Lymph%": "47.7", "Mid%": "4.0", "Gran%": "48.3", "HGB": "12.1",
    "RBC": "4.5", "HCT": "36.0", "MCV": "80.1", "MCH": "26.8",
    "MCHC": "33.6", "RDW-CV": "14.6", "RDW-SD": "36.4", "PLT": "160",
    "MPV": "10.8", "PDW": "15.1", "PCT": "0.172", "P-LCR": "36.2",
}
CBC_23_NOV = {
    "WBC": "4.7", "Lymph#": "1.7", "Mid#": "0.1", "Gran#": "2.9",
    "Lymph%": "36.6", "Mid%": "2.7", "Gran%": "60.7", "HGB": "12.3",
    "RBC": "4.46", "HCT": "36.5", "MCV": "81.9", "MCH": "27.5",
    "MCHC": "33.6", "RDW-CV": "16.6", "RDW-SD": "42.5", "PLT": "159",
    "MPV": "9.8", "PDW": "14.7", "PCT": "0.155", "P-LCR": "27.7",
}
CBC_22_OCT = {
    "WBC": "4.0", "Lymph#": "1.6", "Mid#": "0.2", "Gran#": "2.2",
    "Lymph%": "39.0", "Mid%": "4.9", "Gran%": "56.1", "HGB": "11.4",
    "RBC": "4.24", "HCT": "33.4", "MCV": "78.9", "MCH": "26.8",
    "MCHC": "34.1", "RDW-CV": "13.3", "RDW-SD": "33.7", "PLT": "151",
    "MPV": "10.1", "PDW": "14.9", "PCT": "0.152", "P-LCR": "30.7",
}
CBC_22_DEC = {
    "WBC": "5.8", "Lymph#": "2.2", "Mid#": "0.2", "Gran#": "3.4",
    "Lymph%": "37.9", "Mid%": "3.0", "Gran%": "59.1", "HGB": "12.5",
    "RBC": "4.31", "HCT": "36.2", "MCV": "84.1", "MCH": "29.0",
    "MCHC": "34.5", "RDW-CV": "17.3", "RDW-SD": "46.1", "PLT": "176",
    "MPV": "10.2", "PDW": "14.9", "PCT": "0.179", "P-LCR": "30.0",
}

UA_22_SEP = {
    "Color": "Yellow", "Appearance": "Slightly turbid", "pH": "5.0",
    "Specific Gravity": "1.015", "Leukocyte Esterase": "NIL", "Protein": "Trace",
    "Glucose": "NIL", "Ketones": "NIL", "Bilirubin": "NIL", "Nitrites": "NIL",
    "Blood": "NIL", "Epithelial Cells": "+", "WBC": "NIL",
}
UA_22_OCT = {
    "Color": "Pale yellow", "Appearance": "", "pH": "7.5",
    "Specific Gravity": "1.005", "Leukocyte Esterase": "NIL", "Protein": "NIL",
    "Glucose": "NIL", "Ketones": "NIL", "Bilirubin": "NIL", "Nitrites": "NIL",
    "Blood": "NIL", "Epithelial Cells": "NIL", "WBC": "NIL",
}
UA_23_NOV = {
    "Color": "Pale yellow", "Appearance": "", "pH": "7.5",
    "Specific Gravity": "1.005", "Leukocyte Esterase": "NIL", "Protein": "NIL",
    "Glucose": "NIL", "Ketones": "NIL", "Bilirubin": "NIL", "Nitrites": "NIL",
    "Blood": "NIL", "Epithelial Cells": "+", "WBC": "++",
}
UA_22_DEC = {
    "Color": "Pale yellow", "Appearance": "", "pH": "7.5",
    "Specific Gravity": "1.0010", "Leukocyte Esterase": "+++", "Protein": "Trace",
    "Glucose": "NIL", "Ketones": "NIL", "Bilirubin": "NIL", "Nitrites": "NIL",
    "Blood": "NIL", "Epithelial Cells": "++", "WBC": "++++", "Yeast Cells": "+",
}


def aware(day):
    return timezone.make_aware(datetime.combine(day, time(9, 0)))


def decimal_or_none(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


class Command(BaseCommand):
    help = "Seed Mutoni Scovia's supplied historical antenatal record for Lumina Medical Services."

    def add_arguments(self, parser):
        parser.add_argument("--hospital-name", default="Lumina Medical Services")
        parser.add_argument("--patient-name", default=PATIENT_NAME)
        parser.add_argument("--doctor-username", default="")
        parser.add_argument("--package-name", default="Antenatal")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--record-payment", action="store_true",
            help="Not implemented by default: do not fabricate payment history for the supplied clinical record.",
        )

    def handle(self, *args, **options):
        hospital = Hospital.objects.filter(name__iexact=options["hospital_name"]).first()
        if hospital is None:
            raise CommandError(f"Hospital not found: {options['hospital_name']!r}. Refusing to create data in another tenant.")
        if options["record_payment"]:
            raise CommandError("Payment seeding is intentionally disabled because no payment amount or method was supplied.")

        doctor = self._doctor(hospital, options["doctor_username"])
        self.stdout.write(f"Target hospital: {hospital.name} (id={hospital.pk})")
        self.stdout.write(f"Historical patient: {options['patient_name']}")
        self.stdout.write("October CBC: supplied for 22 Oct 2026 and included.")
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Dry run only — no database changes made."))
            return

        with transaction.atomic():
            patient, created = Patient.objects.get_or_create(
                hospital=hospital,
                name=options["patient_name"],
                defaults={
                    "registration_date": date(2026, 9, 22),
                    "age": "25YRS",
                    "sex": "F",
                },
            )
            patient.age = "25YRS"
            patient.sex = "F"
            patient.registration_date = patient.registration_date or date(2026, 9, 22)
            patient.save(update_fields=["age", "sex", "registration_date"])

            services = self._services(hospital, options["package_name"])
            package = services["package"]
            package.package_services.add(
                services["consultation"], services["cbc"], services["urinalysis"],
                services["malaria"], services["blood_group"], services["rbs"],
                services["rpr"], services["hiv"], services["hepatitis_b"], services["scan"],
            )
            drugs = self._drugs(hospital)
            package.package_drugs.add(*drugs.values())

            first_visit, package_line = self._visit(
                patient, hospital, date(2026, 9, 22), package, doctor,
                visit_number=1, source=None,
                note="First antenatal visit. Normal obstetric scan at 8 weeks 0 days. "
                     "Blood group A positive. RBS 5.6 mmol/L. RPR negative. HIV negative. Hepatitis B negative. "
                     + SEED_MARKER,
            )
            self._consultation(first_visit, doctor, "First antenatal visit.")
            self._cbc(first_visit, services["cbc"], CBC_22_SEP, date(2026, 9, 22), doctor, "B/S: NO MPS seen")
            self._urinalysis(first_visit, services["urinalysis"], UA_22_SEP, date(2026, 9, 22), doctor)
            self._free_result(first_visit, services["blood_group"], "A positive", date(2026, 9, 22), doctor)
            self._free_result(first_visit, services["rbs"], "5.6 mmol/L", date(2026, 9, 22), doctor)
            self._free_result(first_visit, services["rpr"], "Negative", date(2026, 9, 22), doctor)
            self._free_result(first_visit, services["hiv"], "Negative", date(2026, 9, 22), doctor)
            self._free_result(first_visit, services["hepatitis_b"], "Negative", date(2026, 9, 22), doctor)
            self._scan(first_visit, date(2026, 9, 22), doctor)
            self._prescribe(first_visit, drugs["Folic acid tablets"], package_line, doctor, 1, 1, 30)
            self._prescribe(first_visit, drugs["Tetanus toxoid injection"], package_line, doctor, 1, 1, 1)

            visits = [
                (date(2026, 10, 22), UA_22_OCT, CBC_22_OCT, True, ["Fefo tablets", "Fansidar tablets"], "Second antenatal visit. October CBC and urinalysis recorded."),
                (date(2026, 11, 23), UA_23_NOV, CBC_23_NOV, True, ["Fefo tablets", "Fansidar tablets", "Albendazole tablets", "Tetanus toxoid injection"], "Third antenatal visit. Second tetanus toxoid injection recorded."),
                (date(2026, 12, 22), UA_22_DEC, CBC_22_DEC, False, [], "Fourth antenatal visit. Remaining consultation details to be completed by the doctor."),
            ]
            for number, (day, urinalysis, cbc, malaria_done, drug_names, note) in enumerate(visits, start=2):
                visit, _ = self._visit(
                    patient, hospital, day, package, doctor, visit_number=number,
                    source=package_line, note=note + " " + SEED_MARKER,
                )
                self._consultation(visit, doctor, note)
                self._urinalysis(visit, services["urinalysis"], urinalysis, day, doctor)
                if cbc:
                    self._cbc(visit, services["cbc"], cbc, day, doctor, "B/S: NO MPS seen")
                if malaria_done:
                    self._free_result(visit, services["malaria"], "Result not supplied in the source record.", day, doctor)
                for drug_name in drug_names:
                    self._prescribe(visit, drugs[drug_name], package_line, doctor, 1, 1, 30 if "tablets" in drug_name else 1)

            enrollment = ensure_package_enrollment(package_line, created_by=doctor)
            Invoice.objects.update_or_create(
                visit=first_visit,
                defaults={
                    "total_amount": first_visit.total_amount,
                    "status": Invoice.STATUS_PAID if first_visit.total_amount == 0 else Invoice.STATUS_ISSUED,
                    "issued_by": doctor,
                    "notes": "Historical clinical seed; no payment was fabricated.",
                },
            )

        self.stdout.write(self.style.SUCCESS(
            f"Seeded {patient.name} at {hospital.name}: 4 antenatal visits, "
            f"{LabOrder.objects.filter(visit_service__visit__patient=patient).count()} released lab orders, "
            f"and package enrollment {enrollment.pk}."
        ))

    def _doctor(self, hospital, username):
        if username:
            return User.objects.filter(username=username, hospital=hospital).first()
        return User.objects.filter(hospital=hospital, role=User.ROLE_DOCTOR, is_active=True).order_by("id").first()

    def _services(self, hospital, package_name):
        def service(name, category):
            obj, _ = Service.objects.get_or_create(
                hospital=hospital, name=name,
                defaults={"category": category, "price": Decimal("0.00"), "is_active": True},
            )
            return obj

        package = Service.objects.filter(hospital=hospital, category=Service.CATEGORY_PACKAGE, name__iexact=package_name).first()
        if package is None:
            package = Service.objects.create(
                hospital=hospital, name=package_name, category=Service.CATEGORY_PACKAGE,
                price=Decimal("0.00"), max_visits=9, validity_months=12, is_active=True,
            )
        elif package.max_visits is None:
            package.max_visits = 9
            package.save(update_fields=["max_visits"])
        return {
            "package": package,
            "consultation": service("Antenatal Consultation", Service.CATEGORY_CONSULTATION),
            "cbc": self._lab_service(hospital, "CBC", "Complete Blood Count"),
            "urinalysis": self._lab_service(hospital, "Urinalysis", "Urinalysis"),
            "malaria": self._lab_service(hospital, "Malaria Test", "Malaria Rapid Test"),
            "blood_group": self._lab_service(hospital, "Blood Grouping", "Blood Grouping"),
            "rbs": self._lab_service(hospital, "RBS", "RBS"),
            "rpr": self._lab_service(hospital, "RPR", "RPR"),
            "hiv": self._lab_service(hospital, "HIV", "HIV"),
            "hepatitis_b": self._lab_service(hospital, "Hepatitis B", "Hepatitis B"),
            "scan": service("Obstetric Ultrasound", Service.CATEGORY_SCAN),
        }

    def _lab_service(self, hospital, service_name, test_name):
        service = Service.objects.filter(hospital=hospital, name__iexact=service_name).first()
        if service is None:
            service = Service.objects.create(
                hospital=hospital, name=service_name, category=Service.CATEGORY_LAB,
                price=Decimal("0.00"), is_active=True,
            )
        test = LabTest.objects.filter(hospital=hospital, name__iexact=test_name).first()
        if test is None:
            starter = LabTest.objects.filter(name__iexact=test_name, is_starter_template=True).first()
            if starter:
                test = clone_lab_test(starter, hospital)
            else:
                category, _ = ServiceCategory.objects.get_or_create(name="General")
                test = LabTest.objects.create(
                    hospital=hospital, name=test_name, code=test_name[:20].upper().replace(" ", "-"),
                    category=category, result_type=ResultType.FREE_ENTRY,
                )
        service.lab_tests_next.add(test)
        return service

    def _drugs(self, hospital):
        definitions = {
            "Folic acid tablets": (InventoryItem.CATEGORY_DRUG, "tablet"),
            "Fefo tablets": (InventoryItem.CATEGORY_DRUG, "tablet"),
            "Fansidar tablets": (InventoryItem.CATEGORY_DRUG, "tablet"),
            "Albendazole tablets": (InventoryItem.CATEGORY_DRUG, "tablet"),
            "Tetanus toxoid injection": (InventoryItem.CATEGORY_IM, "injection"),
        }
        result = {}
        for name, (category, unit) in definitions.items():
            item, _ = InventoryItem.objects.get_or_create(
                hospital=hospital, name=name,
                defaults={
                    "category": category, "unit": unit, "base_unit": unit,
                    "units_per_pack": 30 if category == InventoryItem.CATEGORY_DRUG else 1,
                    "selling_price": Decimal("0.00"), "current_quantity": 1000,
                    "quantity": 1000, "is_active": True,
                },
            )
            result[name] = item
        return result

    def _visit(self, patient, hospital, day, package, doctor, visit_number, source, note):
        existing = Visit.objects.filter(
            patient=patient, hospital=hospital, notes__contains=SEED_MARKER,
        ).filter(visit_date__date=day).first()
        if existing:
            package_line = existing.package_source or existing.visit_services.filter(service=package).first()
            return existing, package_line
        visit = Visit.objects.create(
            patient=patient, hospital=hospital,
            visit_type=Visit.TYPE_NORMAL if source is None else Visit.TYPE_PACKAGE,
            status=Visit.STATUS_COMPLETED, total_amount=package.price if source is None else Decimal("0.00"),
            parent_visit=source.visit if source else None, package_source=source,
            created_by=doctor, notes=f"Visit {visit_number} of 9. {note}",
        )
        Visit.objects.filter(pk=visit.pk).update(visit_date=aware(day))
        visit.refresh_from_db()
        package_line = VisitService.objects.create(
            visit=visit, service=package, price_at_time=package.price,
            is_approved=True, performed=True, covered_by_package=False,
            notes=f"Historical antenatal package purchase. {SEED_MARKER}" if source is None else "Package reuse visit.",
        ) if source is None else source
        if source is None:
            package_line.package_expires_on = package_expiry(package, day)
            package_line.save(update_fields=["package_expires_on"])
        for service in package.package_services.exclude(pk=package.pk):
            if service.category in {Service.CATEGORY_LAB, Service.CATEGORY_SCAN} and service.name not in {"CBC", "Urinalysis"}:
                continue
        return visit, package_line

    def _line(self, visit, service, package_line):
        line, _ = VisitService.objects.get_or_create(
            visit=visit, service=service,
            defaults={
                "price_at_time": service.price, "is_approved": True, "performed": True,
                "covered_by_package": True, "covering_package": package_line,
                "requested_by_type": VisitService.REQUESTED_BY_INTERNAL_DOCTOR,
            },
        )
        return line

    def _test_for_service(self, service):
        test = service.lab_tests_next.order_by("id").first()
        if not test:
            raise CommandError(f"No LabTest mapping exists for {service.name}.")
        return test

    def _order(self, visit, service, day, doctor):
        line = self._line(visit, service, getattr(visit, "package_source", None) or visit.visit_services.filter(service__category=Service.CATEGORY_PACKAGE).first())
        test = self._test_for_service(service)
        order, _ = LabOrder.objects.get_or_create(
            visit_service=line, test=test,
            defaults={
                "hospital": visit.hospital, "stage": OrderStage.RELEASED,
                "patient_sex": Sex.FEMALE, "patient_age_years": 25,
                "collected_at": aware(day),
            },
        )
        if order.stage != OrderStage.RELEASED:
            order.stage = OrderStage.RELEASED
            order.collected_at = aware(day)
            order.released_at = aware(day)
            order.released_by = doctor
            order.save(update_fields=["stage", "collected_at", "released_at", "released_by"])
        line.performed = True
        line.performed_at = aware(day)
        line.save(update_fields=["performed", "performed_at"])
        return order, test

    def _cbc(self, visit, service, values, day, doctor, notes):
        order, test = self._order(visit, service, day, doctor)
        result, _ = LabResult.objects.get_or_create(order=order, defaults={"result_type": ResultType.PARAMETER_PANEL})
        result.result_type = ResultType.PARAMETER_PANEL
        result.bench_notes = notes
        result.entered_by = doctor
        result.entered_at = aware(day)
        result.reviewed_by = doctor
        result.reviewed_at = aware(day)
        result.released_by = doctor
        result.released_at = aware(day)
        result.save()
        self._parameter_values(result, test, values)

    def _urinalysis(self, visit, service, values, day, doctor):
        order, test = self._order(visit, service, day, doctor)
        result, _ = LabResult.objects.get_or_create(order=order, defaults={"result_type": ResultType.PARAMETER_PANEL})
        result.result_type = ResultType.PARAMETER_PANEL
        result.entered_by = doctor
        result.entered_at = aware(day)
        result.reviewed_by = doctor
        result.reviewed_at = aware(day)
        result.released_by = doctor
        result.released_at = aware(day)
        result.save()
        self._parameter_values(result, test, values)

    def _parameter_values(self, result, test, values):
        result.values.all().delete()
        parameters = {p.name.strip().lower(): p for p in test.parameters.all()}
        aliases = {
            "specific gravity": "specific gravity",
            "sg": "specific gravity",
            "leukocytes": "leukocyte esterase",
            "pus cells": "wbc",
            "hgb": "hemoglobin",
            "hb": "hemoglobin",
            "wbc": "white blood cell count",
            "plt": "platelet count",
            "platelets": "platelet count",
        }
        for index, (label, raw) in enumerate(values.items()):
            key = aliases.get(label.lower(), label.lower())
            parameter = parameters.get(key)
            if parameter is None:
                continue
            numeric = decimal_or_none(raw) if parameter.value_type == ValueType.NUMERIC else None
            range_row = parameter.ranges.order_by("id").first()
            flag = range_row.flag_for(numeric) if range_row and numeric is not None else ("" if str(raw).strip().upper() in {"NIL", "NEGATIVE"} else "")
            ResultValue.objects.create(
                result=result, parameter=parameter, label=parameter.name,
                group_label=parameter.group_label, value_num=numeric,
                value_text="" if numeric is not None else str(raw), unit=parameter.unit,
                ref_display=range_row.display() if range_row else "", flag=flag, sort_order=index,
            )

    def _free_result(self, visit, service, text, day, doctor):
        order, _ = self._order(visit, service, day, doctor)
        result, _ = LabResult.objects.get_or_create(order=order, defaults={"result_type": ResultType.FREE_ENTRY})
        result.result_type = ResultType.FREE_ENTRY
        result.free_text = text
        result.entered_by = doctor
        result.entered_at = aware(day)
        result.reviewed_by = doctor
        result.reviewed_at = aware(day)
        result.released_by = doctor
        result.released_at = aware(day)
        result.save()

    def _scan(self, visit, day, doctor):
        ScanReport.objects.get_or_create(
            visit=visit,
            defaults={
                "sonographer": doctor,
                "scan_type": ScanReport.SCAN_OBSTETRIC,
                "clinical_indication": "First antenatal scan.",
                "findings": "Single normal intrauterine pregnancy measuring 8 weeks 0 days.",
                "impression": "Normal pregnancy at 8 weeks 0 days.",
                "status": ScanReport.STATUS_FINAL,
            },
        )

    def _consultation(self, visit, doctor, note):
        Consultation.objects.update_or_create(
            visit=visit,
            defaults={
                "created_by": doctor,
                "signs_symptoms": "Historical antenatal record.",
                "diagnosis": "Antenatal follow-up.",
                "treatment": "Treatment administered as recorded in the historical source.",
                "package_remarks": note + " Doctor may replace this placeholder with full clinical notes.",
                "outcome": VisitOutcome.ONGOING,
            },
        )

    def _prescribe(self, visit, drug, package_line, doctor, dosage, frequency, duration):
        prescription, _ = Prescription.objects.get_or_create(
            visit=visit, drug=drug,
            defaults={
                "dosage_mg": Decimal(str(dosage)), "frequency_per_day": frequency,
                "duration_days": duration, "total_quantity": Decimal(str(duration * frequency)),
                "number_of_packs": 1, "total_price": Decimal("0.00"),
                "covered_by_package": True, "covering_package": package_line,
                "prescribed_by": doctor, "notes": "Historical antenatal treatment seed.",
            },
        )
        return prescription


def package_expiry(package, day):
    if not package.validity_months:
        return None
    month_index = day.month - 1 + package.validity_months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    import calendar
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))
