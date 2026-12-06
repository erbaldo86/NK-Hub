"""NK wave dispatcher."""
from __future__ import annotations
import json,re
from typing import TYPE_CHECKING,Any,Dict,List,Tuple
if TYPE_CHECKING:
 args:Dict[str,Any]={}
 def phase(name:str)->None:...
 def log(*values:Any)->None:...
 def agent(**kwargs:Any)->Any:...
 def parallel(items:Any,fn:Any)->Any:...
_ALLOWED_LEAF_AGENTS=frozenset(f"NK-{x}" for x in "Arch-Specifier Builder-Agent Specifier-Agent Security-DAST-Auditor RSI-Auditor Scribe-Agent".split())
_DYN_AGENT_RE=re.compile(r"^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_ALLOWED_MODELS=frozenset("inherit flash_lite flash pro".split())
_MAX_WAVE_TASKS=3
_S={"type":"string"}
_DEFAULT_RECEIPT_SCHEMA={"type":"object","properties":{**{k:_S for k in ("mission_id","node_id","status","lane_id","error_sig","summary")},**{k:{"type":"array","items":_S} for k in ("files_touched","checks_passed","residual_risks")},"tokens_used":{"type":"integer"}},"required":["status","summary"]}
def _chk(c,m):
 if not c:raise ValueError(m)
def _normalize_write_path(raw:str)->str:
 return "/".join(p for p in re.sub(r"^(\./)+","",str(raw or "").strip().replace("\\","/")).split("/") if p)
def _paths_overlap(path_a:str,path_b:str)->bool:
 a,b=path_a.casefold(),path_b.casefold()
 return a==b or a.startswith(b+"/") or b.startswith(a+"/")
def _validate_disjoint_write_sets(tasks:List[Any])->None:
 claimed:List[Tuple[int,str]]=[]
 for i,it in enumerate(tasks,1):
  if not isinstance(it,dict):continue
  ws=it.get("declared_write_set")
  if ws is None and isinstance(c:=it.get("capsule"),dict):ws=c.get("declared_write_set")
  if ws is None:continue
  _chk(isinstance(ws,list),f"ws#{i}")
  for np in (p for r in ws if (p:=_normalize_write_path(str(r)))):
   _chk(not any(pi!=i and _paths_overlap(np,pp) for pi,pp in claimed),f"Conflitto write_set #{i}")
   claimed.append((i,np))
def _is_allowed_agent_type(type_name:str)->bool:
 return type_name in _ALLOWED_LEAF_AGENTS or bool(_DYN_AGENT_RE.fullmatch(type_name))
def _validate_single_task(idx:int,item:Any,wave_id:str)->Dict[str,Any]:
 """Valida task."""
 _chk(isinstance(item,dict),f"T#{idx}")
 tn,pr,md=(str(item.get(k) or d).strip() for k,d in (("type_name",""),("prompt",""),("model","inherit")))
 _chk(_is_allowed_agent_type(tn) and bool(pr) and md in _ALLOWED_MODELS,f"T#{idx}")
 _chk((sc:=item.get("schema")) is None or isinstance(sc,dict),f"sc#{idx}")
 return {"type_name":tn,"prompt":pr,"role":str(item.get("role") or f"{wave_id}:{tn}:{idx}").strip(),"model":md,"schema":sc if sc is not None else _DEFAULT_RECEIPT_SCHEMA}
def _validate_dispatch_args(raw_args:Dict[str,Any])->Tuple[str,str,List[Dict[str,Any]]]:
 """Valida args."""
 mid,wid=(str(raw_args.get(k) or "").strip() for k in ("mission_id","wave_id"))
 _chk(bool(mid) and bool(wid),"mid/wid")
 _chk(isinstance(tasks:=raw_args.get("tasks"),list) and 1<=len(tasks)<=_MAX_WAVE_TASKS,"tasks")
 _validate_disjoint_write_sets(tasks)
 return mid,wid,[_validate_single_task(i,it,wid) for i,it in enumerate(tasks,1)]

mission_id, wave_id, validated_tasks = _validate_dispatch_args(args if isinstance(args,dict) else {})
phase(f"{mission_id}::{wave_id}")
log(f"wave {mission_id}/{wave_id} n={len(validated_tasks)}")
wave_results=await parallel(validated_tasks,lambda t:agent(**t,workspace="inherit"))
log(f"ok={len(wave_results)}")
print(json.dumps({"mission_id":mission_id,"wave_id":wave_id,"results":wave_results},ensure_ascii=False))
