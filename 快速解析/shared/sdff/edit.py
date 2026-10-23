"""L3 语义化编辑层：对 ``Document`` 的 in-memory 修改 + 操作历史栈。

为 AI / Web 前端 / 脚本提供领域语义 API，而不是直接 dict 改字段。
所有修改经事务栈记录，可 undo/redo；保存时默认写到 ``.pic.ai_draft`` 副本，
不覆盖原文件——供用户在 VisualField 里试打开后再决定是否 promote。

设计要点：
- 操作历史栈元素 = list[(shape_ref, field_name, old_value, new_value)]
  单字段操作 = 一个 1-元素的 op；多字段操作（如 move_shape）= 多个 tuple 一组
- ``_MISSING`` sentinel 表示"字段不存在"（区别于 None 这个合法值）
- ``begin/commit/rollback`` 提供事务边界（多字段原子操作）
- ``save(as_draft=True)`` 默认写到 ``<name>.pic.ai_draft``，工业安全合规
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .container import Document, SdffError, write
from .shapes import TAG_FIELDS, iter_shapes, shape_tag


# 字段"不存在"哨兵——区别于 None（None 是合法值）
_MISSING = object()


class EditSession:
    """对一个 ``Document`` 的 in-memory 编辑会话。

    典型用法::

        from sdff import load, EditSession
        doc = load("预冷系统.pic")
        sess = EditSession(doc)
        sess.replace_tags({"T1101": "T1201"})
        sess.save()                       # → 预冷系统.pic.ai_draft
        # 用户在 VisualField 里试打开 .ai_draft，OK 后手动覆盖原文件
    """

    def __init__(self, doc: Document) -> None:
        self.doc = doc
        # undo 栈元素是 list[(shape, field, old, new)]；多字段操作共用一个 op
        self._undo_stack: list[list[tuple]] = []
        self._redo_stack: list[list[tuple]] = []
        self._current_op: list[tuple] | None = None

    # ============== 事务 ==============
    def begin(self) -> None:
        """开始一个事务。期间所有修改攒在一起，commit 时进 undo 栈。"""
        if self._current_op is not None:
            raise SdffError("nested begin() — commit or rollback first")
        self._current_op = []

    def commit(self) -> None:
        """提交事务到 undo 栈，清空 redo 栈。"""
        if self._current_op is None:
            raise SdffError("commit() without begin()")
        if self._current_op:
            self._undo_stack.append(self._current_op)
            self._redo_stack.clear()
        self._current_op = None

    def rollback(self) -> None:
        """回滚当前事务——按逆序还原所有修改。"""
        if self._current_op is None:
            return
        for shape, field, old, _new in reversed(self._current_op):
            _apply_field(shape, field, old)
        self._current_op = None

    # ============== 底层 ==============
    def _set(self, shape: dict, field: str, new: Any) -> None:
        """记录并应用单字段修改。

        若当前在事务里（begin...commit 之间），修改记入 _current_op；
        否则自己作为一个独立 op 入栈。
        """
        old = shape.get(field, _MISSING)
        if self._current_op is not None:
            self._current_op.append((shape, field, old, new))
        else:
            self._undo_stack.append([(shape, field, old, new)])
            self._redo_stack.clear()
        _apply_field(shape, field, new)

    # ============== 通用字段 API ==============
    def set_field(self, shape: dict, field: str, value: Any) -> None:
        """通用字段设置。"""
        self._set(shape, field, value)

    def remove_field(self, shape: dict, field: str) -> None:
        """删除字段。"""
        if field in shape:
            self._set(shape, field, _MISSING)

    # ============== 位号 API ==============
    def bind_tag(self, shape: dict, tag: str, field: str = "PV",
                 *, which: str = "strDLTag") -> None:
        """把图素绑到 ``Tag.field``（默认 ``strDLTag``，少数图素用 ``strTag``）。

        - tag 形如 "T1101" 或 "T1101.PV"。
        - field="PV" 时生成的 DLTag 字符串是 ``"T1101.PV"``。
        - 若 tag 已含 "."，视为完整路径，field 参数被忽略。
        """
        if "." in tag:
            full = tag
        else:
            full = f"{tag}.{field}" if field else tag
        self._set(shape, which, full)

    def unbind_tag(self, shape: dict, *, which: str = "strDLTag") -> None:
        """清空位号绑定。"""
        if which in shape:
            self._set(shape, which, _MISSING)

    def list_bindings(self) -> list[tuple[dict, str, str]]:
        """列出当前所有位号绑定。返回 [(shape, field_name, tag_value), ...]"""
        out = []
        for s in iter_shapes(self.doc.shapes):
            for f in TAG_FIELDS:
                v = s.get(f)
                if v:
                    out.append((s, f, v))
        return out

    # ============== 几何 API ==============
    def move_shape(self, shape: dict, dx: int, dy: int) -> None:
        """相对平移。

        支持三种坐标表达：
        - ``left/top/right/bottom``（矩形/容器类）
        - ``startX/startY/endX/endY``（线性图元）
        - ``rawData.rectLeft/Top/Right/Bottom``（弧线/Chord/SCArc）
        """
        self.begin()
        try:
            for f in ("left", "right", "startX", "endX"):
                if f in shape:
                    self._set(shape, f, shape[f] + dx)
            for f in ("top", "bottom", "startY", "endY"):
                if f in shape:
                    self._set(shape, f, shape[f] + dy)
            raw = shape.get("rawData")
            if isinstance(raw, dict):
                for f in ("rectLeft", "rectRight"):
                    if f in raw:
                        self._set(raw, f, raw[f] + dx)
                for f in ("rectTop", "rectBottom"):
                    if f in raw:
                        self._set(raw, f, raw[f] + dy)
            self.commit()
        except Exception:
            self.rollback()
            raise

    def resize_shape(self, shape: dict, w: int, h: int) -> None:
        """设置图素绝对尺寸（只对 left/top/right/bottom 坐标表达有效）。"""
        self.begin()
        try:
            if "left" in shape and "right" in shape:
                self._set(shape, "right", shape["left"] + w)
            if "top" in shape and "bottom" in shape:
                self._set(shape, "bottom", shape["top"] + h)
            self.commit()
        except Exception:
            self.rollback()
            raise

    # ============== 批量 ==============
    def replace_tags(self, mapping: dict[str, str],
                     *, fields: tuple[str, ...] = TAG_FIELDS) -> int:
        """整文档级批量 OldTag→NewTag 子串替换。

        mapping: ``{"T1101": "T1201", "FV110102": "FV110202"}``
        返回替换次数（一个字段被改算一次）。
        """
        if not mapping:
            return 0
        self.begin()
        count = 0
        try:
            for shape in iter_shapes(self.doc.shapes):
                for f in fields:
                    v = shape.get(f)
                    if not v:
                        continue
                    new_v = v
                    for old, new in mapping.items():
                        if old and old in new_v:
                            new_v = new_v.replace(old, new)
                    if new_v != v:
                        self._set(shape, f, new_v)
                        count += 1
            self.commit()
        except Exception:
            self.rollback()
            raise
        return count

    # ============== RefTemplate 实例化 ==============
    def instantiate_ref_template(
        self,
        template_shapes: list[dict],
        x: int,
        y: int,
        tag_map: dict[str, str] | None = None,
    ) -> list[dict]:
        """从模板形状列表创建一个实例，平移到 (x, y) 并做 OldTag→NewTag 替换。

        template_shapes: 模板的 ``lstShape`` 列表（会被深拷贝，不污染源模板）
        x, y: 实例放置的左上角坐标
        tag_map: ``{"OldTag1": "NewTag1", ...}``（子串替换，覆盖原位号）

        返回新实例的 shapes 列表（已深拷贝+平移+位号替换），调用者负责追加到
        目标页面的 ``lstShape``。
        """
        # 深拷贝避免污染模板
        instance = copy.deepcopy(template_shapes)
        # 找模板原点（所有 shape 的最小 left/startX、最小 top/startY）
        min_x = _min_coord(instance, ("left", "startX"))
        min_y = _min_coord(instance, ("top", "startY"))
        dx, dy = x - min_x, y - min_y
        # 平移 + 位号替换（直接修改，不走 undo——这是构造阶段）
        for s in instance:
            if not isinstance(s, dict):
                continue
            for f in ("left", "right", "startX", "endX"):
                if f in s:
                    s[f] = s[f] + dx
            for f in ("top", "bottom", "startY", "endY"):
                if f in s:
                    s[f] = s[f] + dy
            raw = s.get("rawData")
            if isinstance(raw, dict):
                for f in ("rectLeft", "rectRight"):
                    if f in raw:
                        raw[f] = raw[f] + dx
                for f in ("rectTop", "rectBottom"):
                    if f in raw:
                        raw[f] = raw[f] + dy
            if tag_map:
                for f in TAG_FIELDS:
                    v = s.get(f)
                    if not v:
                        continue
                    new_v = v
                    for old, new in tag_map.items():
                        if old and old in new_v:
                            new_v = new_v.replace(old, new)
                    if new_v != v:
                        s[f] = new_v
        return instance

    # ============== 校验 ==============
    def validate(self) -> dict:
        """返回校验信息：图素数、位号绑定数、重复位号。"""
        shapes = list(iter_shapes(self.doc.shapes))
        bindings: dict[str, int] = {}
        for s in shapes:
            t = shape_tag(s)
            if t:
                bindings[t] = bindings.get(t, 0) + 1
        duplicates = {t: n for t, n in bindings.items() if n > 1}
        return {
            "shape_count": len(shapes),
            "tag_bindings": sum(bindings.values()),
            "unique_tags": len(bindings),
            "duplicates": duplicates,
        }

    # ============== 撤销/重做 ==============
    def undo(self) -> bool:
        """撤销最近一次操作。返回是否成功撤销。"""
        if self._current_op is not None:
            self.rollback()
            return True
        if not self._undo_stack:
            return False
        op = self._undo_stack.pop()
        for shape, field, old, _new in reversed(op):
            _apply_field(shape, field, old)
        self._redo_stack.append(op)
        return True

    def redo(self) -> bool:
        """重做最近撤销的操作。返回是否成功重做。"""
        if not self._redo_stack:
            return False
        op = self._redo_stack.pop()
        for shape, field, _old, new in op:
            _apply_field(shape, field, new)
        self._undo_stack.append(op)
        return True

    def history_depth(self) -> tuple[int, int]:
        """返回 ``(undo_depth, redo_depth)``。"""
        return (len(self._undo_stack)
                + (1 if self._current_op else 0),
                len(self._redo_stack))

    # ============== 保存 ==============
    def save(self, path: str | None = None, *,
             preserve_header: bool = True, as_draft: bool = True) -> str:
        """写到磁盘。

        - path=None：用 ``doc.path``；as_draft=True 时自动追加 ``.ai_draft`` 后缀
        - preserve_header=True：复用 ``doc._raw_header`` 保证 round-trip 字节一致
        - as_draft=True：默认安全，避免覆盖原文件；用户试打开 OK 后手动 promote

        返回实际写入的路径。
        """
        target = path or self.doc.path
        if not target:
            raise SdffError("EditSession.save: no path (doc.path=None 且未传 path)")
        if as_draft and path is None:
            p = Path(target)
            target = str(p.parent / (p.name + ".ai_draft"))
        write(self.doc, target, preserve_header=preserve_header)
        return target


# ============== 模块级工具 ==============
def _apply_field(shape: dict, field: str, value: Any) -> None:
    """应用单字段修改。``_MISSING`` 表示删除字段。"""
    if value is _MISSING:
        shape.pop(field, None)
    else:
        shape[field] = value


def _min_coord(shapes: list[dict], fields: tuple[str, ...]) -> int:
    """找所有 shape 里指定字段的最小值。"""
    vals = []
    for s in shapes:
        if not isinstance(s, dict):
            continue
        for f in fields:
            v = s.get(f)
            if isinstance(v, (int, float)):
                vals.append(v)
    return min(vals) if vals else 0


__all__ = ["EditSession"]
