"""Generate presentation-ready 4-Zone GCP + Salesforce + Azure Databricks architecture diagrams.

Outputs:
1. architecture/gcp_enterprise_federation_arch.svg          (Vector SVG for README & Slides)
2. architecture/gcp_enterprise_federation_arch.drawio       (Editable Draw.io mxfile XML)
3. architecture/gcp_enterprise_federation_arch.png          (Standard PNG export, if headless browser available)
4. architecture/gcp_enterprise_federation_arch_highres.png  (2x High-Res PNG export, if headless browser available)
"""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

try:
    from .generate_blueprint import export_png
except ImportError:
    from generate_blueprint import export_png

ROOT_DIR = Path(__file__).resolve().parents[1]
ARCH_DIR = ROOT_DIR / "architecture"
SVG_PATH = ARCH_DIR / "gcp_enterprise_federation_arch.svg"
DRAWIO_PATH = ARCH_DIR / "gcp_enterprise_federation_arch.drawio"
PNG_PATH = ARCH_DIR / "gcp_enterprise_federation_arch.png"
HIGHRES_PNG_PATH = ARCH_DIR / "gcp_enterprise_federation_arch_highres.png"

CANVAS_W = 1840
CANVAS_H = 1080


@dataclass(frozen=True)
class Box:
    id: str
    label: str
    x: int
    y: int
    w: int
    h: int
    fill: str
    stroke: str
    font_color: str = "#0f172a"
    dashed: bool = False
    is_container: bool = False
    font_size: int = 12
    bold: bool = True
    sublabel: str = ""
    badge: str = ""

    def drawio_label(self) -> str:
        title = f"<b>{html.escape(self.label)}</b>" if self.bold else html.escape(self.label)
        if self.sublabel:
            sub = html.escape(self.sublabel).replace("\n", "<br/>")
            return f"{title}<br/><font style='font-size:10px;color:#334155'>{sub}</font>"
        return title

    def drawio_style(self) -> str:
        parts = [
            "rounded=1;whiteSpace=wrap;html=1;",
            f"fillColor={self.fill};",
            f"strokeColor={self.stroke};",
            f"fontColor={self.font_color};",
            f"fontSize={self.font_size};",
            "strokeWidth=2;" if self.is_container or self.bold else "strokeWidth=1.5;",
        ]
        if self.dashed:
            parts.append("dashed=1;dashPattern=6 4;")
        if self.is_container:
            parts.append("verticalAlign=top;align=left;spacingLeft=12;spacingTop=8;container=0;")
        else:
            parts.append("verticalAlign=middle;align=center;spacing=6;")
        return "".join(parts)


@dataclass(frozen=True)
class Edge:
    id: str
    source: str
    target: str
    label: str
    stroke: str
    dashed: bool = False
    bidirectional: bool = False
    exit_x: float = 1.0
    exit_y: float = 0.5
    entry_x: float = 0.0
    entry_y: float = 0.5
    waypoints: tuple[tuple[int, int], ...] = ()
    label_pos: tuple[int, int] | None = None

    def drawio_style(self) -> str:
        parts = [
            "edgeStyle=orthogonalEdgeStyle;rounded=1;orthogonalLoop=1;jettySize=auto;html=1;",
            f"strokeColor={self.stroke};",
            "strokeWidth=2.2;",
            f"fontColor={self.stroke};",
            "fontSize=10;fontStyle=1;labelBackgroundColor=#ffffff;",
            f"exitX={self.exit_x};exitY={self.exit_y};exitDx=0;exitDy=0;",
            f"entryX={self.entry_x};entryY={self.entry_y};entryDx=0;entryDy=0;",
        ]
        if self.dashed:
            parts.append("dashed=1;dashPattern=6 4;")
        if self.bidirectional:
            parts.append("startArrow=classic;startFill=1;endArrow=classic;endFill=1;")
        else:
            parts.append("endArrow=classic;endFill=1;")
        return "".join(parts)


def build_architecture() -> tuple[list[Box], list[Edge]]:
    boxes: list[Box] = [
        # Top Executive Banner
        Box(
            id="banner",
            label="GCP Zero-Trust AI Control Plane — Enterprise Semantic Federation & FinOps Architecture",
            sublabel="Eliminates Semantic Drift (14x Multi-Table Fan-Out Blocked) & Triple-Meter Cost Trap (Data Cloud Credits + Databricks DBUs + LLM Tokens)",
            x=24,
            y=16,
            w=1792,
            h=64,
            fill="#0f172a",
            stroke="#1e293b",
            font_color="#f8fafc",
            font_size=15,
        ),
        # Cross-Cutting Identity & Security Strip
        Box(
            id="identity_strip",
            label="Zero-Trust Identity & Security Fabric:  Entra ID / Salesforce OIDC -> SecurityContext(tenant_id, allowed_regions, roles, trace_id)   |   Zero Static Keys   |   CMEK + Private Link / VPC-SC",
            x=24,
            y=92,
            w=1792,
            h=36,
            fill="#f1f5f9",
            stroke="#64748b",
            font_color="#0f172a",
            font_size=11,
        ),
        # ------------------------------------------------------------------
        # ZONE 1: SALESFORCE HYPERFORCE & DATA CLOUD
        # ------------------------------------------------------------------
        Box(
            id="zone1",
            label="ZONE 1: Salesforce Hyperforce & Data Cloud",
            x=24,
            y=144,
            w=370,
            h=814,
            fill="#f0f9ff",
            stroke="#0284c7",
            dashed=True,
            is_container=True,
            font_color="#075985",
            font_size=12,
        ),
        Box(
            id="sf_ui",
            label="Sales, Service & Deal Desk Personas",
            sublabel="Agentforce UI & Enterprise CRM Copilot\nEmits OIDC Identity + Region Entitlements",
            x=44,
            y=188,
            w=330,
            h=92,
            fill="#e0f2fe",
            stroke="#0369a1",
            badge="CALLER",
        ),
        Box(
            id="sf_data_cloud",
            label="Salesforce Data Cloud (Zero-Copy)",
            sublabel="Consumes Certified Gold Views via Zero-Copy\nZero ETL Duplication | Credits Governed",
            x=44,
            y=328,
            w=330,
            h=96,
            fill="#cffafe",
            stroke="#0891b2",
            badge="ZERO-COPY",
        ),
        Box(
            id="einstein_trust",
            label="Einstein Trust Layer",
            sublabel="Prompt Grounding | Toxicity Filter\nZero LLM Data Retention Policy",
            x=44,
            y=476,
            w=330,
            h=94,
            fill="#bae6fd",
            stroke="#0284c7",
            badge="TRUST",
        ),
        Box(
            id="sf_private_connect",
            label="Salesforce Private Connect",
            sublabel="Named Credentials (OAuth 2.0 JWT + mTLS 1.3)\nRoutes to GCP Apigee (No Public Egress)",
            x=44,
            y=624,
            w=330,
            h=100,
            fill="#a5f3fc",
            stroke="#0e7490",
            badge="EGRESS",
        ),
        Box(
            id="sf_trap_note",
            label="Meter 1 Guarded: Data Cloud Credits",
            sublabel="Cached & grain-locked semantic calls avoid\nunbounded Data Cloud scan/compute burn",
            x=44,
            y=776,
            w=330,
            h=92,
            fill="#ecfeff",
            stroke="#06b6d4",
            dashed=True,
        ),
        # ------------------------------------------------------------------
        # ZONE 2: AZURE DATABRICKS UNITY CATALOG ZERO-COPY
        # ------------------------------------------------------------------
        Box(
            id="zone2",
            label="ZONE 2: Azure Private VNet — Databricks Unity Catalog",
            x=420,
            y=144,
            w=418,
            h=814,
            fill="#eff6ff",
            stroke="#1d4ed8",
            dashed=True,
            is_container=True,
            font_color="#1e3a8a",
            font_size=12,
        ),
        Box(
            id="adls_medallion",
            label="ADLS Gen2 Delta Lake (CMEK Encrypted)",
            sublabel="Bronze (CDC) -> Silver (Conformed) -> Gold\n5-Table Relational Grain (Accounts..Tickets)",
            x=440,
            y=188,
            w=378,
            h=92,
            fill="#dbeafe",
            stroke="#1d4ed8",
            badge="STORAGE",
        ),
        Box(
            id="uc_container",
            label="Unity Catalog Semantic Governance (No Ad-Hoc SQL)",
            x=440,
            y=318,
            w=378,
            h=404,
            fill="#e0f2fe",
            stroke="#0369a1",
            is_container=True,
            font_color="#0c4a6e",
            font_size=11,
        ),
        Box(
            id="uc_views",
            label="Certified Grain-Locked Views (CTE Pre-Agg)",
            sublabel="v_account_arr_summary & v_regional_revenue_kpis\nBlocks 14x Cartesian Fan-Out ($2.8M -> $200K)",
            x=458,
            y=352,
            w=342,
            h=88,
            fill="#bae6fd",
            stroke="#0284c7",
            badge="NO FAN-OUT",
        ),
        Box(
            id="uc_rls",
            label="DB-Native RLS & Dynamic Column Masks",
            sublabel="Enforces tenant_id + allowed_regions at Engine\nFail-Closed Session Context | Tax/PII Masked",
            x=458,
            y=476,
            w=342,
            h=88,
            fill="#bae6fd",
            stroke="#0284c7",
            badge="RLS + MASK",
        ),
        Box(
            id="uc_delta_sharing",
            label="Delta Sharing & Iceberg Uniform",
            sublabel="Zero-Copy Federation to Salesforce Data Cloud\n& GCP Control Plane (Single Source of Truth)",
            x=458,
            y=600,
            w=342,
            h=96,
            fill="#93c5fd",
            stroke="#1d4ed8",
            badge="DELTA SHARE",
        ),
        Box(
            id="dbx_warehouse",
            label="Meter 2 Guarded: Databricks SQL DBUs",
            sublabel="3000ms statement_timeout + max_rows Cap\nRedis Cache Hits = 0 DBUs Consumed",
            x=440,
            y=746,
            w=378,
            h=96,
            fill="#dbeafe",
            stroke="#1e40af",
            badge="DBU GUARD",
        ),
        Box(
            id="dbx_local_equiv",
            label="Local Dev Parity: PostgreSQL 16 RLS",
            sublabel="schema.sql + semantic_views.sql + mcp_readonly\n1:1 Contract Parity via SemanticBackend ABC",
            x=440,
            y=864,
            w=378,
            h=74,
            fill="#eff6ff",
            stroke="#3b82f6",
            dashed=True,
        ),
        # ------------------------------------------------------------------
        # ZONE 3: GCP ZERO-TRUST AI CONTROL PLANE
        # ------------------------------------------------------------------
        Box(
            id="zone3",
            label="ZONE 3: GCP VPC Service Controls — Zero-Trust AI Control Plane",
            x=864,
            y=144,
            w=552,
            h=814,
            fill="#f0fdf4",
            stroke="#15803d",
            dashed=True,
            is_container=True,
            font_color="#14532d",
            font_size=12,
        ),
        Box(
            id="gcp_apigee",
            label="Apigee API Gateway + VPC Service Controls",
            sublabel="Zero-Egress Perimeter | Validates OIDC -> SecurityContext\nPrivate Service Connect Ingress (No Public Internet)",
            x=884,
            y=188,
            w=512,
            h=86,
            fill="#dcfce7",
            stroke="#16a34a",
            badge="PERIMETER",
        ),
        Box(
            id="gcp_mcp",
            label="Cloud Run MCP Gateway (SemanticBackend + metrics.yaml)",
            sublabel="Allow-Listed Metrics Only | Parameterized Filters | Row & Timeout Caps\nBlocks Raw Text-to-SQL | Swappable PG <-> Unity Catalog Adapter",
            x=884,
            y=308,
            w=512,
            h=96,
            fill="#bbf7d0",
            stroke="#047857",
            badge="MCP GATEWAY",
        ),
        Box(
            id="gcp_cascade",
            label="Vertex AI Cascade Router (CascadeModelRouter)",
            x=884,
            y=438,
            w=512,
            h=190,
            fill="#fefce8",
            stroke="#ca8a04",
            is_container=True,
            font_color="#854d0e",
            font_size=11,
        ),
        Box(
            id="gemini_flash",
            label="Tier 1: gemini-2.5-flash",
            sublabel="Fast Single-Metric Lookups\nConf >= 0.75 & Schema Valid",
            x=902,
            y=474,
            w=218,
            h=82,
            fill="#dcfce7",
            stroke="#15803d",
            badge="FLASH",
        ),
        Box(
            id="gemini_pro",
            label="Tier 2: gemini-2.5-pro",
            sublabel="Multi-Hop Synthesis OR\nAuto-Escalate on Low Conf/Fail",
            x=1160,
            y=474,
            w=218,
            h=82,
            fill="#fef08a",
            stroke="#a16207",
            badge="PRO",
        ),
        Box(
            id="finops_breaker",
            label="Meter 3 Guarded: DeterministicBudgetGuardrail (Circuit Breaker)",
            sublabel="Max 4 Hops | 8,000 Tokens/Req | Daily Tenant USD Cap -> CircuitBreakerTrippedError",
            x=902,
            y=566,
            w=476,
            h=50,
            fill="#fef9c3",
            stroke="#b45309",
            font_size=11,
        ),
        Box(
            id="gcp_cache",
            label="Memorystore for Redis (TtlResponseCache)",
            sublabel="SHA-256 Key: (tenant_id, sorted(regions), metric_id, sorted_filters)\nCache Hit = $0.00 LLM Cost & 0 DB Calls | Zero Cross-Region Leak",
            x=884,
            y=640,
            w=512,
            h=96,
            fill="#d1fae5",
            stroke="#0d9488",
            badge="TENANT CACHE",
        ),
        Box(
            id="gcp_sdp_kms",
            label="Cloud SDP (DLP) + Cloud KMS (CMEK) + Secret Manager",
            sublabel="In-Transit PII/Secret Redaction | Sovereign CMEK Keys | Zero Static Secrets\nZero Data Retention (ZDR) Enforced on Vertex AI Inference Endpoints",
            x=884,
            y=758,
            w=512,
            h=102,
            fill="#ecfdf5",
            stroke="#059669",
            badge="DLP + KMS",
        ),
        Box(
            id="gcp_ready_badge",
            label="Vendor-Neutral Control Plane (interfaces.py & security_context.py)",
            sublabel="Contracts, Cascade Router, Breakers, Cache & Audit Run Standalone",
            x=884,
            y=878,
            w=512,
            h=60,
            fill="#f0fdf4",
            stroke="#16a34a",
            dashed=True,
            font_size=11,
        ),
        # ------------------------------------------------------------------
        # ZONE 4: OBSERVABILITY, IMMUTABLE AUDIT & CI EVAL GATE
        # ------------------------------------------------------------------
        Box(
            id="zone4",
            label="ZONE 4: Telemetry, Immutable Audit & CI Gate",
            x=1442,
            y=144,
            w=374,
            h=814,
            fill="#faf5ff",
            stroke="#7e22ce",
            dashed=True,
            is_container=True,
            font_color="#581c87",
            font_size=12,
        ),
        Box(
            id="otel_collector",
            label="OpenTelemetry & Cloud Logging",
            sublabel="Propagates trace_id Across All 4 Zones\nTracks Hops, Escalations, Latency & Cost",
            x=1462,
            y=194,
            w=334,
            h=100,
            fill="#f3e8ff",
            stroke="#7e22ce",
            badge="OTEL",
        ),
        Box(
            id="splunk_audit",
            label="Splunk HEC / SIEM Hash-Chained Audit",
            sublabel="HashChainedJsonAuditSink (JSONL -> HEC)\nSHA-256 prev_hash Chain | verify_chain()",
            x=1462,
            y=334,
            w=334,
            h=112,
            fill="#ede9fe",
            stroke="#6d28d9",
            badge="TAMPER-EVIDENT",
        ),
        Box(
            id="ci_eval_gate",
            label="CI/CD Golden Eval Regression Gate",
            sublabel="golden_dataset.yaml (10 Multi-Table Queries)\nBlocks Deploy on Drift, Leak, or Cost Regression",
            x=1462,
            y=486,
            w=334,
            h=112,
            fill="#fce7f3",
            stroke="#be185d",
            badge="10/10 PASS",
        ),
        Box(
            id="ciso_scorecard",
            label="Executive & CISO Approval Gates",
            sublabel="• 0% Fan-Out Revenue Inflation (14x Prevented)\n• 100% DB-Level Tenant & Region Isolation\n• Triple-Meter CPI Spend Under Hard Caps\n• Cryptographic Audit Integrity Verified",
            x=1462,
            y=640,
            w=334,
            h=168,
            fill="#f8fafc",
            stroke="#475569",
            badge="EXIT GATES",
        ),
        Box(
            id="tracer_bullet",
            label="Production Cloud Integration Target",
            sublabel="Cloud Run + Vertex AI + Unity Catalog Views\nSwaps Cleanly via SemanticBackend ABC",
            x=1462,
            y=834,
            w=334,
            h=104,
            fill="#fef3c7",
            stroke="#d97706",
            dashed=True,
        ),
        # Bottom Legend Strip
        Box(
            id="legend",
            label="Legend:   [Blue Dashed] Zero-Copy Delta Sharing (No ETL)    [Cyan] Salesforce Private Connect (mTLS + OIDC)    [Emerald] Governed MCP & Tenant Cache ($0 Hit)    [Amber] Flash->Pro Cascade & Triple-Meter Breakers    [Purple] Splunk Hash-Chained Audit & Golden Eval Gate",
            x=24,
            y=978,
            w=1792,
            h=74,
            fill="#f8fafc",
            stroke="#64748b",
            font_color="#1e293b",
            font_size=11,
        ),
    ]

    edges: list[Edge] = [
        # Zone 1 internal & Zero-Copy from Zone 2
        Edge("e_ui_dc", "sf_ui", "sf_data_cloud", "Ask + OIDC", "#0369a1", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        Edge("e_dc_trust", "sf_data_cloud", "einstein_trust", "Grounded Context", "#0891b2", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        Edge("e_trust_pc", "einstein_trust", "sf_private_connect", "Policy Checked", "#0284c7", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        # ADLS -> UC Views -> Delta Sharing
        Edge("e_adls_uc", "adls_medallion", "uc_views", "Medallion Gold", "#1d4ed8", exit_x=0.84, exit_y=1.0, entry_x=0.84, entry_y=0.0, label_pos=(758, 299)),
        Edge("e_views_rls", "uc_views", "uc_rls", "Grain Locked", "#0284c7", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        Edge("e_rls_ds", "uc_rls", "uc_delta_sharing", "RLS Applied", "#1d4ed8", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        # Delta Sharing -> Salesforce Data Cloud (Zero-Copy)
        Edge("e_ds_sf", "uc_delta_sharing", "sf_data_cloud", "Zero-Copy Share", "#2563eb", dashed=True, exit_x=0.0, exit_y=0.5, entry_x=1.0, entry_y=0.5, waypoints=((407, 648), (407, 376)), label_pos=(407, 512)),
        # Salesforce Private Connect -> GCP Apigee
        Edge("e_pc_apigee", "sf_private_connect", "gcp_apigee", "Private Connect (OAuth JWT + mTLS)", "#0e7490", bidirectional=True, exit_x=1.0, exit_y=0.5, entry_x=0.0, entry_y=0.5, waypoints=((407, 674), (407, 964), (851, 964), (851, 231)), label_pos=(629, 964)),
        # Apigee -> MCP Gateway -> Unity Catalog / DBX
        Edge("e_apigee_mcp", "gcp_apigee", "gcp_mcp", "SecurityContext", "#16a34a", exit_x=0.5, exit_y=1.0, entry_x=0.5, entry_y=0.0),
        Edge("e_mcp_uc", "gcp_mcp", "uc_views", "Metric Query", "#047857", bidirectional=True, exit_x=0.0, exit_y=0.65, entry_x=1.0, entry_y=0.72, waypoints=((851, 370), (851, 415)), label_pos=(851, 418)),
        # MCP <-> Cache & Cascade Router
        Edge("e_mcp_cache", "gcp_mcp", "gcp_cache", "Scoped Cache", "#0d9488", bidirectional=True, exit_x=1.0, exit_y=0.5, entry_x=1.0, entry_y=0.5, waypoints=((1406, 356), (1406, 688)), label_pos=(1354, 628)),
        Edge("e_mcp_flash", "gcp_mcp", "gemini_flash", "Tier 1 Lookup", "#15803d", exit_x=0.25, exit_y=1.0, entry_x=0.5, entry_y=0.0, label_pos=(1011, 421)),
        Edge("e_mcp_pro", "gcp_mcp", "gemini_pro", "Tier 2 Synthesis", "#a16207", exit_x=0.75, exit_y=1.0, entry_x=0.5, entry_y=0.0, label_pos=(1268, 421)),
        Edge("e_flash_pro", "gemini_flash", "gemini_pro", "Escalate", "#b45309", dashed=True, exit_x=1.0, exit_y=0.5, entry_x=0.0, entry_y=0.5, label_pos=(1140, 515)),
        # Zone 3 -> Zone 4 Telemetry, Audit & CI
        Edge("e_gcp_otel", "gcp_apigee", "otel_collector", "trace_id", "#7e22ce", exit_x=1.0, exit_y=0.5, entry_x=0.0, entry_y=0.5, label_pos=(1429, 236)),
        Edge("e_router_splunk", "gcp_cascade", "splunk_audit", "Audit Chain", "#6d28d9", exit_x=1.0, exit_y=0.35, entry_x=0.0, entry_y=0.5, waypoints=((1423, 504), (1423, 390)), label_pos=(1423, 412)),
        Edge("e_mcp_ci", "gcp_mcp", "ci_eval_gate", "Eval Gate", "#be185d", dashed=True, exit_x=1.0, exit_y=0.8, entry_x=0.0, entry_y=0.5, waypoints=((1434, 385), (1434, 542)), label_pos=(1434, 542)),
    ]

    return boxes, edges


def validate_layout(boxes: list[Box]) -> None:
    leaf_boxes = [b for b in boxes if not b.is_container]
    for b in boxes:
        if b.x < 0 or b.y < 0 or (b.x + b.w) > CANVAS_W or (b.y + b.h) > CANVAS_H:
            raise ValueError(f"Box '{b.id}' exceeds canvas bounds ({CANVAS_W}x{CANVAS_H}).")
    for i, a in enumerate(leaf_boxes):
        for b in leaf_boxes[i + 1 :]:
            overlap_x = a.x < (b.x + b.w) and (a.x + a.w) > b.x
            overlap_y = a.y < (b.y + b.h) and (a.y + a.h) > b.y
            if overlap_x and overlap_y:
                raise ValueError(f"Overlap detected between '{a.id}' and '{b.id}'.")


def generate_svg(boxes: list[Box], edges: list[Edge]) -> str:
    box_map = {b.id: b for b in boxes}
    unique_colors = sorted({e.stroke for e in edges})

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CANVAS_W}" height="{CANVAS_H}" viewBox="0 0 {CANVAS_W} {CANVAS_H}">',
        f'<rect width="{CANVAS_W}" height="{CANVAS_H}" fill="#ffffff"/>',
        "<defs>",
        '  <filter id="cardShadow" x="-2%" y="-2%" width="104%" height="106%">',
        '    <feDropShadow dx="0" dy="2" stdDeviation="2.5" flood-color="#0f172a" flood-opacity="0.08"/>',
        "  </filter>",
    ]
    for color in unique_colors:
        cid = color.lstrip("#")
        lines.append(
            f'  <marker id="arrow-{cid}" viewBox="0 0 10 10" refX="9" refY="5" '
            f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M 0 1 L 10 5 L 0 9 z" fill="{color}"/></marker>'
        )
    lines.append("</defs>")

    ordered = [b for b in boxes if b.is_container] + [b for b in boxes if not b.is_container]
    for b in ordered:
        dash = ' stroke-dasharray="7,4"' if b.dashed else ""
        sw = "2" if b.is_container else "1.6"
        flt = "" if b.is_container else ' filter="url(#cardShadow)"'
        lines.append(
            f'<rect x="{b.x}" y="{b.y}" width="{b.w}" height="{b.h}" rx="10" ry="10" '
            f'fill="{b.fill}" stroke="{b.stroke}" stroke-width="{sw}"{dash}{flt}/>'
        )
        if b.is_container:
            lines.append(
                f'<text x="{b.x + 14}" y="{b.y + 22}" font-family="Segoe UI, Inter, Arial, sans-serif" '
                f'font-size="{b.font_size}" font-weight="700" fill="{b.font_color}">{html.escape(b.label)}</text>'
            )
            continue

        if b.badge:
            bw = max(62, int(len(b.badge) * 6.5 + 14))
            bx = b.x + b.w - bw - 8
            by = b.y + 7
            lines.append(
                f'<rect x="{bx}" y="{by}" width="{bw}" height="17" rx="4" fill="{b.stroke}"/>'
                f'<text x="{bx + bw / 2}" y="{by + 12}" text-anchor="middle" '
                f'font-family="Segoe UI, Inter, Arial, sans-serif" font-size="9" font-weight="700" '
                f'fill="#ffffff">{html.escape(b.badge)}</text>'
            )

        cx = b.x + b.w / 2
        sub_lines = b.sublabel.split("\n") if b.sublabel else []
        block_h = 16 + len(sub_lines) * 15
        top_offset = 12 if b.badge else 0
        start_y = b.y + top_offset + ((b.h - top_offset - block_h) / 2) + 12
        lines.append(
            f'<text x="{cx}" y="{start_y}" text-anchor="middle" '
            f'font-family="Segoe UI, Inter, Arial, sans-serif" font-size="{b.font_size}" '
            f'font-weight="700" fill="{b.font_color}">{html.escape(b.label)}</text>'
        )
        sub_fill = "#cbd5e1" if b.fill == "#0f172a" else "#334155"
        for idx, sl in enumerate(sub_lines, start=1):
            lines.append(
                f'<text x="{cx}" y="{start_y + idx * 15}" text-anchor="middle" '
                f'font-family="Segoe UI, Inter, Arial, sans-serif" font-size="10.5" '
                f'fill="{sub_fill}">{html.escape(sl)}</text>'
            )

    edge_points: list[tuple[Edge, list[tuple[float, float]]]] = []
    for e in edges:
        src = box_map[e.source]
        dst = box_map[e.target]
        sx = src.x + src.w * e.exit_x
        sy = src.y + src.h * e.exit_y
        tx = dst.x + dst.w * e.entry_x
        ty = dst.y + dst.h * e.entry_y
        pts = [(sx, sy), *e.waypoints, (tx, ty)]
        edge_points.append((e, pts))
        pts_str = " ".join(f"{px},{py}" for px, py in pts)
        dash = ' stroke-dasharray="6,4"' if e.dashed else ""
        cid = e.stroke.lstrip("#")
        start_mk = f' marker-start="url(#arrow-{cid})"' if e.bidirectional else ""
        lines.append(
            f'<polyline points="{pts_str}" fill="none" stroke="{e.stroke}" stroke-width="2.2"{dash} '
            f'marker-end="url(#arrow-{cid})"{start_mk}/>'
        )

    for e, pts in edge_points:
        if e.label:
            if e.label_pos is not None:
                mx, my = e.label_pos
            else:
                best_seg = max(
                    range(len(pts) - 1),
                    key=lambda idx: abs(pts[idx + 1][0] - pts[idx][0]) + abs(pts[idx + 1][1] - pts[idx][1]),
                )
                mx = (pts[best_seg][0] + pts[best_seg + 1][0]) / 2
                my = (pts[best_seg][1] + pts[best_seg + 1][1]) / 2
            pw = max(84, int(len(e.label) * 6.0 + 18))
            lines.append(
                f'<rect x="{mx - pw / 2}" y="{my - 10}" width="{pw}" height="18" rx="4" '
                f'fill="#ffffff" fill-opacity="0.97" stroke="{e.stroke}" stroke-opacity="0.4" stroke-width="1"/>'
                f'<text x="{mx}" y="{my + 3}" text-anchor="middle" '
                f'font-family="Segoe UI, Inter, Arial, sans-serif" font-size="9.5" '
                f'font-weight="700" fill="{e.stroke}">{html.escape(e.label)}</text>'
            )

    lines.append("</svg>")
    return "\n".join(lines)


def generate_drawio_xml(boxes: list[Box], edges: list[Edge]) -> str:
    mxfile = ET.Element(
        "mxfile",
        attrib={
            "host": "app.diagrams.net",
            "agent": "v2-core-Enterprise-Architecture-Generator",
            "version": "24.7.17",
            "type": "device",
        },
    )
    diagram = ET.SubElement(
        mxfile,
        "diagram",
        attrib={"id": "gcp-enterprise-federation", "name": "GCP Enterprise Federation"},
    )
    model = ET.SubElement(
        diagram,
        "mxGraphModel",
        attrib={
            "dx": str(CANVAS_W),
            "dy": str(CANVAS_H),
            "grid": "1",
            "gridSize": "10",
            "guides": "1",
            "tooltips": "1",
            "connect": "1",
            "arrows": "1",
            "fold": "1",
            "page": "1",
            "pageScale": "1",
            "pageWidth": str(CANVAS_W),
            "pageHeight": str(CANVAS_H),
            "math": "0",
            "shadow": "0",
        },
    )
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", attrib={"id": "0"})
    ET.SubElement(root, "mxCell", attrib={"id": "1", "parent": "0"})

    for box in boxes:
        cell = ET.SubElement(
            root,
            "mxCell",
            attrib={
                "id": box.id,
                "value": box.drawio_label(),
                "style": box.drawio_style(),
                "vertex": "1",
                "parent": "1",
            },
        )
        ET.SubElement(
            cell,
            "mxGeometry",
            attrib={
                "x": str(box.x),
                "y": str(box.y),
                "width": str(box.w),
                "height": str(box.h),
                "as": "geometry",
            },
        )

    for edge in edges:
        cell = ET.SubElement(
            root,
            "mxCell",
            attrib={
                "id": edge.id,
                "value": edge.label,
                "style": edge.drawio_style(),
                "edge": "1",
                "parent": "1",
                "source": edge.source,
                "target": edge.target,
            },
        )
        geom = ET.SubElement(cell, "mxGeometry", attrib={"relative": "1", "as": "geometry"})
        if edge.waypoints:
            arr = ET.SubElement(geom, "Array", attrib={"as": "points"})
            for wx, wy in edge.waypoints:
                ET.SubElement(arr, "mxPoint", attrib={"x": str(wx), "y": str(wy)})

    ET.indent(mxfile, space="  ")
    return ET.tostring(mxfile, encoding="unicode", xml_declaration=True)


def main() -> None:
    ARCH_DIR.mkdir(parents=True, exist_ok=True)
    boxes, edges = build_architecture()
    validate_layout(boxes)
    SVG_PATH.write_text(generate_svg(boxes, edges), encoding="utf-8")
    DRAWIO_PATH.write_text(generate_drawio_xml(boxes, edges), encoding="utf-8")
    std_ok = export_png(SVG_PATH, PNG_PATH, scale=1)
    high_ok = export_png(SVG_PATH, HIGHRES_PNG_PATH, scale=2)
    png_msg = ""
    if std_ok:
        png_msg += f", {PNG_PATH}"
    if high_ok:
        png_msg += f", {HIGHRES_PNG_PATH}"
    print(f"Generated {SVG_PATH}, {DRAWIO_PATH}{png_msg} ({len(boxes)} nodes, {len(edges)} flows).")


if __name__ == "__main__":
    main()
