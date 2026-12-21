"""Bound device JWTs and synthetic publications only."""
from urllib.parse import urlencode

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import RoleChoices
from apps.finance.models import FundingSource, FundingSourceType
from apps.mobile_sync import schema_reference_pack as wire
from apps.mobile_sync.writers import sync_boundary
from .test_reference_pack import PackFixture, SETTINGS
from .test_sync import BASE

ROOT = BASE + "finance/reference-packs/"
HEADERS = {"HTTP_X_MOBILE_FINANCE_VERSION": "1", "HTTP_X_MOBILE_FINANCE_REFERENCE_PACK_VERSION": "1"}


@override_settings(**SETTINGS, MOBILE_SYNC_FINANCIAL_REFERENCE_PACK_API=True)
class ReferencePackHTTPTests(PackFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.prepare()

    def read(self, part, schema, cursor=None):
        url = ROOT + part + (("?" + urlencode({"cursor": cursor})) if cursor else "")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url, **HEADERS)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("X-Mobile-Finance-Reference-Pack-Version", response["Vary"])
        self.assertLessEqual(len(response.content), 131072)
        self.assertLess(len(queries), 200)
        self.validate(response.data, schema)
        self.assertEqual(response.data["offline_cache_seconds"], 0)
        self.assertFalse(response.data["financial_uploads"])
        print(f"Reference {part.split('/')[-1]} bytes={len(response.content)} queries={len(queries)}")
        return response.data

    def test_bootstrap_and_changed_source_converge_without_exposing_private_fields(self):
        before = self.snapshot()
        manifest = self.read("bootstrap", wire.MANIFEST)
        page = self.read(manifest["snapshot_id"] + "/pages", wire.PAGE, manifest["next_page_cursor"])
        self.assertEqual(len(page["entities"]), 3)
        self.assertEqual(self.snapshot(), before)
        source = self.extra()
        with sync_boundary():
            source.description = "Approved updated selection"
            source.save(update_fields=["description"])
        after = self.snapshot()
        delta = self.read("changes", wire.DELTA, page["delta_cursor"])
        self.assertTrue(delta["run_complete"])
        self.assertEqual(len(delta["changes"]), 2)
        self.assertNotIn("PRIVATE-NOTES", str(delta))
        rows = {row["entity_uuid"]: row for row in page["entities"]}
        for change in delta["changes"]:
            rows[change["entity_uuid"]] = change
        published = sorted((row["payload"]["reference"]["source_type"], row["payload"]["reference"]["label"])
            for row in rows.values() if row["entity_type"] == "finance.funding_selection")
        # Owner capital is deliberately labelled generically, even for an authorized reader.
        current = sorted(FundingSource.objects.values_list("source_type", "description"))
        self.assertEqual([kind for kind, _ in published], [kind for kind, _ in current])
        for (kind, label), (_, description) in zip(published, current, strict=True):
            if kind == FundingSourceType.OWNER_CAPITAL:
                self.assertNotEqual(label, description)
            else:
                self.assertEqual(label, description)
        self.assertEqual(self.snapshot(), after)

    def test_gates_precede_auth_and_negotiation_is_independent(self):
        for flag in ("MOBILE_SYNC_FINANCIAL_REFERENCE_PACK_API", "MOBILE_SYNC_FINANCIAL_REFERENCE_PACKS",
                "MOBILE_SYNC_FINANCIAL_PUBLICATION", "MOBILE_SYNC_FINANCIAL_REFERENCES", "MOBILE_SYNC_FINANCIAL_READS",
                "MOBILE_SYNC_CAPTURE", "MOBILE_SYNC_ENABLED"):
            with override_settings(**{flag: False}), self.assertNumQueries(0):
                response = self.client.get(ROOT + "bootstrap", HTTP_AUTHORIZATION="Bearer invalid")
                self.assertEqual(response.status_code, 503)
                self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(self.client.get(ROOT + "bootstrap", HTTP_X_MOBILE_FINANCE_VERSION="1",
            HTTP_X_MOBILE_FINANCE_REFERENCES_VERSION="1").status_code, 409)
        for path in ("bootstrap?actor=1", "changes", "changes?cursor=a&cursor=b", "changes?cursor=invalid"):
            self.assertEqual(self.client.get(ROOT + path, **HEADERS).status_code, 400)
        self.assertEqual(self.client.post(ROOT + "bootstrap", **HEADERS).status_code, 405)

    def test_other_registration_and_downgrade_cannot_follow_signed_cursor_or_download(self):
        manifest = self.read("bootstrap", wire.MANIFEST)
        url = ROOT + manifest["snapshot_id"] + "/pages?" + urlencode({"cursor":manifest["next_page_cursor"]})
        other, *_ = self.register(self.user)
        self.assertEqual(other.get(url, **HEADERS).status_code, 409)
        for role in (RoleChoices.GENERAL_WORKER, RoleChoices.STAKE_HOLDER):
            self.role(role)
            for path in (url, ROOT + "bootstrap", ROOT + "changes?cursor=invalid"):
                response = self.client.get(path, **HEADERS)
                self.assertEqual(response.status_code, 403)
                self.assertFalse(set(response.data) & {"manifest", "changes", "entities"})
                self.assertIn("no-store", response["Cache-Control"])
