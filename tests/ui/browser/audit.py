"""واجهة بايثون لفاحص الصفحة (audit.js) وaxe-core."""
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIT_JS = (HERE / "audit.js").read_text(encoding="utf-8")
AXE_PATH = HERE / "vendor" / "axe.min.js"

_AXE_RUN = """async () => {
  const r = await axe.run(document, { resultTypes: ['violations'] });
  return r.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target.join(' ').slice(0, 80)) }));
}"""


@dataclass
class AuditResult:
    checks: dict = field(default_factory=dict)  # اسم الفحص ← قائمة أوصاف المخالفات


def run_audit(page, *, mobile=False, axe=True):
    result = AuditResult(checks=dict(page.evaluate(AUDIT_JS, {"mobile": mobile})))
    if axe:
        page.add_script_tag(path=str(AXE_PATH))
        for violation in page.evaluate(_AXE_RUN):
            result.checks[f"axe:{violation['id']}"] = [f"{violation['impact']}: {n}" for n in violation["nodes"]]
    return result


def audit_counts(result):
    return {name: len(items) for name, items in sorted(result.checks.items())}
