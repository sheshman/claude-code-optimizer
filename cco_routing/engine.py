"""Pure, deterministic routing over an explicit task description."""
from dataclasses import asdict, dataclass

PROFILES = {
    "quality-first":"Keep the current model and effort. Suggest scoped working methods.",
    "adaptive":"Suggest a model for clearly low-risk read-only tasks, with approval.",
    "economy":"Offer Haiku only for simple, localized, low-risk read-only tasks.",
    "custom":"Apply explicit project or global task rules within the same quality gates.",
}
KINDS = ("unknown","implementation","documentation","research","planning","architecture",
         "security","debug","database","review","test","build")
RISKS = ("unknown","low","normal","high","critical")
COMPLEXITIES = ("unknown","simple","medium","complex")
SCOPES = ("unknown","file","module","repository")
MODELS = ("keep","sonnet","haiku","opus","opusplan")
READ_ONLY_KINDS = {"documentation","research","planning"}
PROTECTED = {"unknown","architecture","security","debug","database","review"}
ROLE = {
    "architecture":"architecture","security":"security-review","review":"code-review",
    "debug":"debug","database":"database","test":"test","documentation":"documentation",
    "research":"repository-research",
}
METHODS = ("direct","targeted-read","code-index")
PHASE5 = {
    "filter_fixture_total_tokens":[13607,12246],
    "simple_review_main_loop_tokens":[12125,16527],
    "simple_review_seconds":[3.74,8.57],
    "scope":"Observed fixtures. Values are evidence for review, with no projected savings.",
}


@dataclass(frozen=True)
class Task:
    kind: str = "unknown"
    risk: str = "unknown"
    complexity: str = "unknown"
    scope: str = "unknown"
    read_only: bool = False
    independent_review: bool = False
    large_output: bool = False
    resume: bool = False


@dataclass(frozen=True)
class Available:
    memory: bool = False
    index: bool = False
    filter: bool = False
    specialist: bool = False


@dataclass(frozen=True)
class History:
    tool_calls: int = 0
    largest_output_bytes: int = 0
    subagent_calls: int = 0


def validate_config(value):
    if not isinstance(value,dict) or set(value)-{"enabled","profile","model_approval","rules"}:
        raise ValueError("Invalid routing configuration keys")
    for flag in ("enabled","model_approval"):
        if flag in value and type(value[flag]) is not bool:
            raise ValueError(f"{flag} must be a boolean")
    if "profile" in value and value["profile"] not in PROFILES:
        raise ValueError("Unknown routing profile")
    rules = value.get("rules",{})
    if not isinstance(rules,dict) or not rules.keys()<=set(KINDS):
        raise ValueError("Rules must map task kinds to settings")
    for rule in rules.values():
        if not isinstance(rule,dict) or set(rule)-{"method","model"} or not rule:
            raise ValueError("A rule may specify method and model")
        if rule.get("method","direct") not in METHODS or rule.get("model","keep") not in MODELS:
            raise ValueError("Unknown routing method or model in custom rule")
    return value


def decide(task,config,available=Available(),history=History(),approval=None):
    profile = config["profile"]
    enabled = config["enabled"]
    protected = (task.kind in PROTECTED or task.risk in ("unknown","high","critical")
                 or task.complexity=="unknown" or task.scope=="unknown")
    output = {
        "enabled":enabled,"profile":profile,"protected":protected,"methods":["direct"],
        "specialist":None,"model":"keep","model_suggestion":None,"launch_argv":None,
        "effort":"keep","reasons":[],"history":asdict(history),"evidence":{},
    }

    def reason(code,message):
        output["reasons"].append({"code":code,"message":message})

    if not enabled:
        reason("disabled","Routing is off. Continue in the current session.")
        return output

    if task.resume:
        if available.memory:
            output["methods"].append("persistent-memory")
            reason("resume-memory","Read the compact project state first.")
        else:
            reason("memory-unavailable","No local project state was found.")

    rule = config["rules"].get(task.kind,{}) if profile=="custom" else {}
    broad = task.scope in ("module","repository")
    desired = rule.get("method","code-index" if broad else "targeted-read" if task.scope=="file" else "direct")
    if desired=="code-index" and available.index:
        output["methods"].extend(("code-index","targeted-read"))
        reason("index","Use scoped index candidates, then read source and verify freshness.")
    elif desired in ("code-index","targeted-read"):
        output["methods"].append("targeted-read")
        reason("targeted-read","Start with native targeted source reading and expand as verification requires.")

    if task.kind in ("test","build") and (task.large_output or history.largest_output_bytes>=65536):
        if available.filter:
            output["methods"].append("output-filter")
            reason("filter","Use the active reversible filter for known human-readable output. Review the original on diagnostic failures.")
            output["evidence"]["filter_fixture_total_tokens"] = PHASE5["filter_fixture_total_tokens"]
        else:
            reason("filter-unavailable","Filtering requires a configured active mode and archive. Use native output.")

    if task.independent_review:
        if task.complexity in ("simple","unknown") or task.scope=="unknown":
            reason("agent-overhead","Use the main session for a simple or insufficiently scoped task.")
            output["evidence"]["simple_review_main_loop_tokens"] = PHASE5["simple_review_main_loop_tokens"]
            output["evidence"]["simple_review_seconds"] = PHASE5["simple_review_seconds"]
        elif history.subagent_calls:
            reason("reuse-evidence","Review existing specialist evidence before launching another agent.")
        elif not ROLE.get(task.kind) or not available.specialist:
            reason("agent-unavailable","No enabled specialist matches this scoped task.")
        else:
            output["specialist"] = "cco-"+ROLE[task.kind]
            output["methods"].append("specialist")
            reason("single-specialist","Delegate one bounded independent review with existing evidence. Verify its findings in the main session.")

    safe_model_task = (
        not protected and task.kind in READ_ONLY_KINDS and task.read_only
        and task.risk=="low" and task.scope in ("file","module")
        and task.complexity in ("simple","medium")
    )
    choice = "keep"
    if protected:
        reason("protected-model","Preserve the current model and effort for protected or underspecified work.")
    elif safe_model_task:
        if profile=="adaptive":
            choice = "sonnet"
        elif profile=="economy" and task.complexity=="simple" and task.scope=="file" and task.kind!="planning":
            choice = "haiku"
        elif profile=="custom":
            choice = rule.get("model","keep")
            if choice=="haiku" and (task.complexity!="simple" or task.scope!="file" or task.kind=="planning"):
                choice = "keep"
            if choice=="opusplan" and task.kind!="planning":
                choice = "keep"
    if choice=="keep":
        if not protected:
            reason("preserve-model","Keep this session's model and effort.")
        if approval is not None:
            reason("approval-unused","There is no eligible model suggestion to approve.")
        return output

    output["model_suggestion"] = choice
    if choice=="opusplan":
        reason("opusplan","Native OpusPlan uses Opus in Plan Mode and Sonnet during execution.")
    if not config["model_approval"] or approval!=choice:
        reason("model-confirmation","A launch handoff requires enabled model approval and this exact alias on the current recommendation.")
    else:
        output["launch_argv"] = ["claude","--model",choice]
        reason("manual-handoff","Use the approved command manually for a new session. Claude's provider and organization policy govern availability.")
    return output
