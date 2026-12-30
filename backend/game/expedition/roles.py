"""G09 動態角色（`lab_roles`；SPEC-COOP §3、docs/plans/w4-lab.md §2.1）。純函式，lab.py 呼叫。

- 角色清單由模型給（ActivityLab.roles；日影 operator／observer／verifier／explainer）。
- 依加入順序分派；人數少於角色數時連續合併（後面的人多兼）：4 角色 2 人 → `operator+observer`、
  `verifier+explainer`；3 人 → 第三人兼 `verifier+explainer`；1 人全部。人數多於角色數時多出的人共同擔任查證者
  （`verifier`，w4-rulings §6；模型角色已含查證者時才是 None），仍各自提交私人證據。
- `rotate`：下一次同一組人再開組時輪換首位。
- 控制項 → 擁有角色（CONTROL_ROLE）；模型的控制項不在表上時沒有擁有者（沿用 P0 的單一控制權規則）。
"""
from __future__ import annotations

from typing import Optional, Sequence

SHARED_ROLE = "verifier"      # 人數多於角色數：多出的人共同查證（SPEC-EXP-AI §4.1 第 4 步；w4-rulings §6 港口角色）

CONTROL_ROLE = {"sun": "operator", "mark": "observer", "compare": "verifier", "reason_draft": "explainer",
                "page": "reader"}


def labels(roles: Sequence[str], n: int) -> list[Optional[str]]:
    """n 人 → 各自的角色標籤（依座位順序）。"""
    k = len(roles)
    if n <= 0 or k == 0:
        return [None] * max(n, 0)
    if n >= k:
        extra = SHARED_ROLE if SHARED_ROLE not in roles else None
        return list(roles) + [extra] * (n - k)
    base, extra = divmod(k, n)
    out, i = [], 0
    for slot in range(n):
        size = base + (1 if slot >= n - extra else 0)
        out.append("+".join(roles[i:i + size]))
        i += size
    return out


def assign(members: Sequence[str], roles: Sequence[str], rotate: int = 0) -> dict[str, Optional[str]]:
    """依加入順序（輪換 rotate 位）分派：{user: 角色標籤 | None}。"""
    n = len(members)
    if n == 0:
        return {}
    r = rotate % n
    order = list(members[r:]) + list(members[:r])
    return dict(zip(order, labels(roles, n)))


def role_set_id(assignment: dict[str, Optional[str]], members: Sequence[str], rotate: int = 0) -> Optional[str]:
    """角色組合 ID：座位順序的標籤以 / 連接（沒有角色的座位不列）。"""
    n = len(members)
    if n == 0:
        return None
    r = rotate % n
    order = list(members[r:]) + list(members[:r])
    return "/".join(assignment[u] for u in order if assignment.get(u))


def has_role(label: Optional[str], role: str) -> bool:
    return bool(label) and role in label.split("+")


def owner(control_id: str, assignment: dict[str, Optional[str]]) -> Optional[str]:
    """控制項的擁有者（角色含 CONTROL_ROLE[control_id] 的人）；沒有就 None。"""
    role = CONTROL_ROLE.get(control_id)
    if role is None:
        return None
    return next((u for u, lab in assignment.items() if has_role(lab, role)), None)
