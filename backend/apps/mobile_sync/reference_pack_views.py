"""Authenticated online reference pages, separate from grants and command transport."""
from django.utils.cache import patch_vary_headers
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response

from . import reference_pack as packs, schema_reference_pack as wire
from .commands.financial import _gate
from .errors import SyncError
from .financial_views import FINANCIAL_HEADER
from .schema_reference_api import openapi_responses
from .views import SyncAPIView

VERSION = "X-Mobile-Finance-Reference-Pack-Version"
HEADERS = [FINANCIAL_HEADER, OpenApiParameter(VERSION, int, required=True, location=OpenApiParameter.HEADER, enum=[1])]
CURSOR = OpenApiParameter("cursor", str, required=True, description="Exact signed continuation for this device and session.")


class ReferencePackView(SyncAPIView):
    http_method_names = ["get"]
    needs_cursor = False

    def initial(self, request, *args, **kwargs):
        _gate("MOBILE_SYNC_FINANCIAL_REFERENCE_PACK_API")
        packs._gates()
        super().initial(request, *args, **kwargs)
        if request.headers.get("X-Mobile-Finance-Version") != "1" or request.headers.get(VERSION) != "1":
            raise SyncError("unsupported_protocol", "Financial and reference pack versions 1 are required.", 409)
        query = request.query_params
        if (request.body or set(query) != ({"cursor"} if self.needs_cursor else set()) or
                self.needs_cursor and (len(query.getlist("cursor")) != 1 or not 1 <= len(query["cursor"]) <= 4096)):
            raise SyncError("malformed_request", "Use the original reference continuation without overrides.")

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store, max-age=0"
        patch_vary_headers(response, ("Authorization", "X-Mobile-Finance-Version", VERSION))
        return response


class ReferenceManifestView(ReferencePackView):
    @extend_schema(operation_id="mobile_financial_pack_bootstrap", parameters=HEADERS,
        responses=openapi_responses(wire.MANIFEST))
    def get(self, request):
        return Response(packs.begin_reference_pack(request.user, request.mobile_session, request.auth))


class ReferencePageView(ReferencePackView):
    needs_cursor = True

    @extend_schema(operation_id="mobile_financial_pack_page", parameters=[*HEADERS, CURSOR],
        responses=openapi_responses(wire.PAGE))
    def get(self, request, snapshot_id):
        return Response(packs.reference_pack_page(str(snapshot_id), request.query_params["cursor"],
            request.user, request.mobile_session, request.auth))


class ReferenceChangesView(ReferencePackView):
    needs_cursor = True

    @extend_schema(operation_id="mobile_financial_pack_changes", parameters=[*HEADERS, CURSOR],
        responses=openapi_responses(wire.DELTA))
    def get(self, request):
        return Response(packs.reference_pack_changes(request.query_params["cursor"], request.user,
            request.mobile_session, request.auth))
