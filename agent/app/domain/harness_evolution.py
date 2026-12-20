"""Harness 改进提案合同；只描述补丁，不执行模型输出的命令。"""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

EDITABLE = frozenset({
    'app/application/harness/loop_detector.py',
    'app/application/agents/context_policy.py',
    'app/infrastructure/resilience.py',
})


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Observation(StrictModel):
    """不接受买家原文、工具参数或原始输出，只接收归一化诊断。"""
    case_id: str = Field(pattern=r'^[a-z0-9-]{1,80}$')
    category: Literal['loop', 'timeout', 'context_capacity', 'schema', 'premature_stop', 'success']
    source_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    component: Literal['loop', 'resilience', 'context']
    elapsed_ms: float = Field(default=0.0, ge=0, le=86400000, allow_inf_nan=False)


class Edit(StrictModel):
    path: str
    before: str = Field(min_length=1, max_length=16000)
    after: str = Field(min_length=1, max_length=16000)

    @model_validator(mode='after')
    def restricted(self):
        if self.path not in EDITABLE or self.before == self.after:
            raise ValueError('补丁只允许修改已开放的 Harness 组件，且必须有变化')
        return self


class Probe(StrictModel):
    case_id: str = Field(pattern=r'^[a-z0-9-]{1,80}$')
    kind: Literal['loop_stall', 'loop_progress', 'loop_sessions', 'loop_invalid_config', 'context_bounds']
    calls: int = Field(default=3, ge=2, le=20)


class Proposal(StrictModel):
    title: str = Field(min_length=1, max_length=160)
    evidence_cases: list[str] = Field(min_length=1, max_length=40)
    hypothesis: str = Field(min_length=1, max_length=2400)
    expected_effect: str = Field(min_length=1, max_length=1200)
    risks: list[str] = Field(min_length=1, max_length=8)
    edits: list[Edit] = Field(min_length=1, max_length=6)
    regressions: list[Probe] = Field(min_length=1, max_length=12)

    @model_validator(mode='after')
    def unique_probes(self):
        ids = [p.case_id for p in self.regressions]
        if len(ids) != len(set(ids)):
            raise ValueError('回归用例编号不能重复')
        return self
