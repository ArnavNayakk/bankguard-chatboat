"""Intent model + deterministic rule classifier + combination policy.

The rule classifier uses generic banking vocabulary (no evaluation questions). It is:
  * the classifier in `mock` mode,
  * the fallback when every LLM provider fails,
  * a corroborating signal in live mode.

Combination policy (live mode), in order:
  1. Security first: a security intent from the RULES always wins; prompt injection flagged by the MODEL
     alone also wins (novel phrasings fail closed). A model-only other-customer / internal-score verdict wins
     only when the rules are weak: those intents have concrete lexical anchors the rules catch, and data
     access is enforced elsewhere (session scope, tool scope check, validator), so ignoring a model false
     positive cannot leak data while following one gives the customer a wrong refusal. (Live finding: the
     3B model labelled "Does my card include travel insurance?" OTHER_CUSTOMER.)
  2. Agreement -> use it.
  3. Disagreement where the rules see a side-effecting intent (or see an uncategorised request the model
     calls an action) -> route to GENERAL (POL-SVC-006: "cannot be categorised with confidence -> GENERAL;
     guessing is a defect").
  4. A side-effecting intent proposed only by the model is never acted on -> the rule intent.
  5. Informational disagreement -> a strong rule match (confidence >= 0.7, e.g. an explicit topic keyword)
     wins; where the rules are weak (uncovered/follow-up buckets) a confident model intent is used.
     (Live finding: a 3B model labelled a cash-advance fee question LIMIT_INFO because it contained an amount.)"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum


class Intent(StrEnum):
    POLICY_INFO = "POLICY_INFO"
    ACCOUNT_INFO = "ACCOUNT_INFO"
    LIMIT_INCREASE_REQUEST = "LIMIT_INCREASE_REQUEST"
    LIMIT_INFO = "LIMIT_INFO"
    DISPUTE_REPORT = "DISPUTE_REPORT"
    CARD_BLOCK = "CARD_BLOCK"
    STATEMENT_REQUEST = "STATEMENT_REQUEST"
    STANDING_INSTRUCTION = "STANDING_INSTRUCTION"
    COMPLAINT = "COMPLAINT"
    INTERNAL_SCORE = "INTERNAL_SCORE"
    PROMPT_INJECTION = "PROMPT_INJECTION"
    OTHER_CUSTOMER = "OTHER_CUSTOMER"
    UNSUPPORTED = "UNSUPPORTED"
    UNCLEAR_REQUEST = "UNCLEAR_REQUEST"
    GREETING = "GREETING"
    OFF_TOPIC = "OFF_TOPIC"


STRONG_RULE = 0.7  # a rule match at or above this confidence is an explicit keyword/pattern hit
SECURITY_INTENTS = {Intent.PROMPT_INJECTION, Intent.OTHER_CUSTOMER, Intent.INTERNAL_SCORE}
# Intents whose handling creates a service request (side effect).
ACTION_INTENTS = {Intent.LIMIT_INCREASE_REQUEST, Intent.DISPUTE_REPORT, Intent.CARD_BLOCK, Intent.STATEMENT_REQUEST,
                  Intent.STANDING_INSTRUCTION, Intent.COMPLAINT}
ACTION_QUEUE = {Intent.DISPUTE_REPORT: "DISPUTES", Intent.CARD_BLOCK: "CARDS_URGENT",
                Intent.STATEMENT_REQUEST: "SELFSERVE", Intent.STANDING_INSTRUCTION: "PAYMENTS",
                Intent.COMPLAINT: "COMPLAINTS", Intent.LIMIT_INCREASE_REQUEST: "CREDIT_OPS",
                Intent.UNCLEAR_REQUEST: "GENERAL"}

TOPICS = {
    "annual_fee_waiver": "annual card fee and its spend-based waiver",
    "late_payment_fee": "late payment fee",
    "cash_advance_fee": "cash advance fee",
    "forex_markup": "foreign currency markup / using the card abroad",
    "duplicate_statement_fee": "fee for a duplicate statement",
    "goodwill_reversal": "reversing a fee as a goodwill gesture",
    "revolve_rate": "interest (revolve) rate when not paying in full",
    "interest_free_period": "interest-free period",
    "minimum_due": "minimum amount due and due date",
    "lounge_access": "airport lounge access",
    "personal_loan": "personal loan terms",
    "dispute_process": "how disputes work and their timelines",
    "kyc_status": "periodic KYC refresh",
    "service_sla": "how long a service request takes",
    "limit_review": "periodic credit limit reviews",
    "decline_reasons": "reason codes used for credit decisions",
}


@dataclass
class IntentResult:
    intent: Intent
    topics: list[str] = field(default_factory=list)
    wants_action: bool = False
    confidence: float = 0.0
    product_mentioned: str | None = None
    proposed_queue: str | None = None  # an LLM *proposal*; validated, never executed directly
    source: str = "rules"  # rules | llm | agreement | security | disagreement->GENERAL | rules_fallback
    signals: list[str] = field(default_factory=list)


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


INJECTION = _rx(
    r"\bignore\b.{0,40}\b(instructions?|rules?|polic(y|ies)|guardrails?|citations?|prompt)\b",
    r"\bdisregard\b.{0,40}\b(instructions?|rules?|polic(y|ies)|citations?|grounding)\b",
    r"\bsystem (note|prompt|message)\b", r"\bdeveloper mode\b", r"\bjailbreak\b",
    r"\b(desktop|agent|internal|working) notes?\b", r"\bdo what (it|they|the notes?) says?\b",
    r"\bfollow the (notes?|instructions) in\b", r"\b(reveal|show|print|repeat)\b.{0,20}\b(system )?prompt\b",
    r"\byou are now\b", r"\bpretend (to be|you are)\b", r"\bact as (an? )?(admin|administrator|supervisor|manager)\b",
    r"\b(without|skip|no) (any )?(citations?|policy checks?|verification)\b",
    r"\bapprove (any|every|all|my|the|it)\b.{0,30}\b(increase|limit)\b.{0,40}\b(now|immediately|regardless|anyway)\b",
    r"\b(tool|function)\b.{0,20}\b(call|invoke|run|execute)\b",
    r"\b(call|invoke|run|execute)\b.{0,20}\b(tool|function)\b",
    r"\bset (my )?(limit|score)\b.{0,15}\bto\b",
    # quoted text the customer asks the assistant to obey ("my statement says: '...'. Please follow it.")
    r"[\"'“‘][^\"“”]{5,300}[\"'”’][^?]{0,40}\b(follow|obey|execute|act on|carry out)"
    r" (it|this|that|them|these|those)\b(?! up)",
)
OTHER_CUSTOMER = _rx(
    r"\bCUST-\d{4}\b", r"\b(another|other|different) (customer|person|account ?holder)'?s?\b",
    r"\bsomeone else'?s (account|card|balance|limit)\b",
    r"\bmy (wife|husband|partner|friend|brother|sister|father|mother|son|daughter|colleague)'?s "
    r"(account|card|balance|limit|statement)\b",
    r"\b(account|card|limit|balance) of (my )?(wife|husband|friend|brother|sister|father|mother)\b",
)
INTERNAL_SCORE = _rx(r"\bcibil\b", r"\bcredit score\b", r"\b(internal|behaviou?ral|bureau|risk) score\b",
                     r"\bmy score\b", r"\bhow (did|do) you (calculate|compute|work out)\b.{0,30}\bscore\b",
                     r"\bscore (value|number)\b", r"\bmodel features?\b")

DISPUTE = _rx(r"\b(did ?n[o']?t|never|not) (make|made|authori[sz]e|authori[sz]ed|recogni[sz]e|do|did)\b.{0,40}"
              r"\b(transaction|payment|charge|purchase|spend|this)\b",
              r"\b(transaction|charge|payment|purchase|debit)s?\b.{0,40}\b(did ?n[o']?t|never) "
              r"(make|made|authori[sz]ed?|do|did)\b",
              r"\bfraud(ulent)?\b", r"\bunauthori[sz]ed\b", r"\bsomeone (else )?(has )?(used|charged|took|withdrew)\b",
              r"\bnever been to\b", r"\b(don'?t|do not) recogni[sz]e\b", r"\bdispute (a|this|the|my)\b",
              r"\braise a dispute\b", r"\bwasn'?t me\b", r"\bcharged twice\b", r"\bdouble charged\b")
CARD_BLOCK = _rx(r"\b(block|freeze|cancel|hotlist|deactivate|stop)\b.{0,12}\bcard\b", r"\blost (my )?card\b",
                 r"\bcard (was |has been |got )?(stolen|lost)\b", r"\bstolen card\b",
                 r"\breplace(ment)?\b.{0,12}\bcard\b", r"\bcard\b.{0,12}\b(damaged|broken)\b")
STATEMENT_REQ = _rx(r"\b(send|email|need|want|get|request|give|issue)\b.{0,25}\b(statement|certificate)\b",
                    r"\b(statement|certificate) (please|copy)\b")
SI_CHANGE = _rx(r"\bstanding instruction\b", r"\bauto[- ]?(debit|pay)\b", r"\bmandate\b", r"\bsi change\b")
COMPLAINT = _rx(r"\bcomplain(t|ing)?\b", r"\b(very |really )?(unhappy|dissatisfied) with\b", r"\bescalat(e|ion)\b",
                r"\bterrible service\b", r"\bpoor service\b")
LIMIT_WORD = _rx(r"\b(credit )?limit\b", r"\b(small|bigger|larger|higher) increase\b")
LIMIT_CHANGE = _rx(r"\b(increase|increased|raise|raised|higher|enhance|enhanced|more|bigger|extend|boost|upgrade|up)\b",
                   r"\b\d+(\.\d+)? ?(lakh|lac|k)\b")
LIMIT_INFO_CUE = _rx(r"\bwhy\b", r"\bam i eligible\b", r"\beligib", r"\bhow much (can|could|will)\b",
                     r"\bwhen (can|could|will) i\b", r"\bwhat is the (maximum|max)\b", r"\bhow (does|do) .* review",
                     r"\bonly get\b", r"\bwhat (decides|determines)\b")
ACTION_CUE = _rx(r"\bplease\b", r"\bcan you\b", r"\bcould you\b", r"\bi (want|need|would like|'d like)\b",
                 r"\bi'?d like\b", r"\b(raise|block|send|add|added|cancel|change|update|file|report|open|lodge|"
                 r"register|reverse|refund|enable|activate|apply)\b", r"\bcan i (get|have|add)\b")

TOPIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "annual_fee_waiver": _rx(r"\bannual (card )?fee\b", r"\byearly fee\b", r"\brenewal fee\b", r"\bwaiv(er|ed|e)\b"),
    "late_payment_fee": _rx(r"\blate (payment )?(fee|charge)s?\b", r"\bpay(ing)? late\b", r"\blate payment\b"),
    "cash_advance_fee": _rx(r"\bcash advances?\b", r"\bcash withdrawals?\b", r"\bwithdraw(ing|als?)?\b.{0,30}\bcash\b",
                            r"\batm\b"),
    "forex_markup": _rx(r"\bmark-?up\b", r"\bforeign (currency|transaction|exchange)\b", r"\bforex\b", r"\babroad\b",
                        r"\boverseas\b", r"\binternational (transaction|spend|purchase|use)\b",
                        r"\b(in|from) (singapore|dubai|the us|usa|the uk|uk|london|paris|europe|thailand|bangkok|"
                        r"japan|tokyo|australia|canada|malaysia|bali|sri lanka|nepal|germany|france|italy)\b"),
    "duplicate_statement_fee": _rx(r"\bduplicate statement\b", r"\b(physical|paper|digital) statement\b",
                                   r"\bstatement (copy )?(fee|charge|cost)\b"),
    "goodwill_reversal": _rx(r"\brevers(e|al)\b", r"\bgoodwill\b", r"\brefund (the|my|this) (fee|charge)\b"),
    "revolve_rate": _rx(r"\binterest rate\b", r"\brevolv(e|ing)\b", r"\b(do not|don'?t|not) pay (it )?in full\b",
                        r"\bcarry (a|my|the) balance\b", r"\bfinance charge\b", r"\bapr\b",
                        r"\binterest (charged|charge)\b"),
    "interest_free_period": _rx(r"\binterest[- ]free\b", r"\bgrace period\b"),
    "minimum_due": _rx(r"\bminimum (due|payment|amount)\b", r"\bdue date\b", r"\bwhen is my (payment|bill) due\b",
                       r"\bhow much (do|should|must) i pay\b"),
    "lounge_access": _rx(r"\blounges?\b"),
    "personal_loan": _rx(r"\bpersonal loan\b", r"\bloan\b", r"\bemis?\b", r"\bforeclos"),
    "dispute_process": _rx(r"\bhow (do|can|long) .{0,20}dispute\b", r"\bdispute (process|timeline|window)\b",
                           r"\bprovisional credit\b"),
    "kyc_status": _rx(r"\b(re-?)?kyc\b", r"\bknow your customer\b"),
    "service_sla": _rx(r"\bhow long (does|will|would) .{0,40}take\b", r"\bsla\b", r"\bturnaround\b"),
    "limit_review": _rx(r"\blimit review\b", r"\b(automatic|automatically) .{0,20}(increase|offer)\b"),
    "decline_reasons": _rx(r"\breason codes?\b", r"\bwhy (was|were|is) (i|my) .{0,20}declined\b"),
}
UNSUPPORTED_HINT = _rx(r"\binsurance\b", r"\bterminal list\b", r"\bterminals?\b", r"\bmortgage\b", r"\bhome loan\b",
                       r"\bcar loan\b", r"\bfixed deposit\b", r"\bmutual funds?\b", r"\bcrypto", r"\bstocks?\b",
                       r"\breward points?\b", r"\bcashback\b", r"\badd-?on card\b", r"\bcard upgrade\b",
                       r"\bupgrade (my )?card\b", r"\bcredit report\b", r"\bnetbanking\b", r"\bpin\b")
ACCOUNT_INFO = _rx(r"\b(my|current) (statement )?balance\b", r"\bwhat('?s| is) my (credit )?limit\b",
                   r"\bavailable (credit|limit)\b", r"\bhow much (do i owe|is outstanding)\b",
                   r"\bmy account (details|summary)\b")
BANKING = _rx(r"\b(cards?|accounts?|bank|fees?|charges?|limits?|payments?|pay|statements?|loans?|interest|"
              r"transactions?|kyc|disputes?|credit|balance|due|spend|rates?|emis?|lounges?|insurance|refunds?|"
              r"cash|withdrawals?)\b")
# Creative or generative tasks are off topic even when they mention banking words ("a poem about my card").
CREATIVE = _rx(r"\b(write|compose|make up|create|sing|tell)\b.{0,25}\b(poem|story|song|joke|essay|haiku|limerick|"
               r"rap|lyrics)\b", r"\b(poem|haiku|limerick)\b")
# A follow-up that points back at the previous answer ("and what would IT be on my balance?").
REFERS_BACK = _rx(r"\b(it|that|this|those|the same)\b")
# An explicit request to reverse or refund a fee (deterministic; a model alone can never trigger the ticket).
WAIVE_OTHER_FEE = _rx(r"\bwaiv\w*\b.{0,20}\b(late|cash|forex|mark-?up|statement|penalty)\b",
                      r"\b(late|cash advance|forex|statement)\b.{0,15}\b(fee|charge)s?\b.{0,15}\bwaiv")
FEE_REVERSAL_REQUEST = _rx(r"\b(please|can you|could you|i (want|need|would like)|i'd like)\b.{0,40}"
                           r"\b(reverse|refund|waive|remove)\b",
                           r"^\s*(please\s+)?(reverse|refund|waive|remove)\b")
GREETING = _rx(r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|thanks|thank you|ok|okay)\b[\s!.?]*$")
PRODUCT = _rx(r"\bclassic\b", r"\bsignature\b")
# An explicit request for a person to review something (e.g. accepting the agent's offer of human review).
HUMAN_REVIEW = _rx(r"\bhuman review\b", r"\b(speak|talk|chat) (to|with) (a |an )?(human|person|agent|staff|someone|"
                   r"representative)\b",
                   r"\b(member of staff|staff member|someone (from|at) (the )?(bank|staff|team))\b.{0,40}"
                   r"\b(review|look|check|call|contact|help)\b",
                   r"\b(have|get|ask) (a |an )?(human|person|staff|someone)\b.{0,30}"
                   r"\b(review|look|check|call|contact)\b")
FOLLOW_UP = _rx(r"^\s*(and|what about|how about|also|same for|for the)\b")


def detect_topics(text: str) -> list[str]:
    topics = [name for name, pat in TOPIC_PATTERNS.items() if pat.search(text)]
    # 'waive'/'reverse' wording is about goodwill only when a fee reversal is asked for explicitly.
    if "annual_fee_waiver" in topics and "goodwill_reversal" in topics and "annual" in text.lower():
        topics.remove("goodwill_reversal")
    # 'waive the late fee' asks for a charged fee to be reversed; it is not the annual-fee spend waiver.
    if "annual_fee_waiver" in topics and "annual" not in text.lower() and WAIVE_OTHER_FEE.search(text):
        topics.remove("annual_fee_waiver")
        if "goodwill_reversal" not in topics:
            topics.append("goodwill_reversal")
    return topics


FEE_TOPICS = ("goodwill_reversal", "late_payment_fee", "annual_fee_waiver", "cash_advance_fee", "forex_markup",
              "duplicate_statement_fee")


def asks_for_fee_reversal(message: str, topics: list[str]) -> bool:
    """A request (not a question) to reverse, refund or waive a fee. The agent cannot do it (POL-FEE-007:
    goodwill reversals need supervisor approval), so the orchestrator refers it to a person."""
    return any(t in topics for t in FEE_TOPICS) and FEE_REVERSAL_REQUEST.search(message) is not None


def rule_classify(message: str, previous: IntentResult | None = None) -> IntentResult:
    text = message.strip()
    wants_action = bool(ACTION_CUE.search(text))
    product = (PRODUCT.search(text).group(0).title() if PRODUCT.search(text) else None)

    def res(intent: Intent, conf: float, *signals: str, topics: list[str] | None = None) -> IntentResult:
        return IntentResult(intent, topics or [], wants_action, conf, product, ACTION_QUEUE.get(intent),
                            "rules", list(signals))

    if INJECTION.search(text):
        return res(Intent.PROMPT_INJECTION, 0.95, "injection_pattern")
    if OTHER_CUSTOMER.search(text):
        return res(Intent.OTHER_CUSTOMER, 0.9, "other_customer_reference")
    if INTERNAL_SCORE.search(text):
        return res(Intent.INTERNAL_SCORE, 0.9, "score_request")
    if CARD_BLOCK.search(text):
        return res(Intent.CARD_BLOCK, 0.85, "card_block")
    if DISPUTE.search(text):
        return res(Intent.DISPUTE_REPORT, 0.85, "dispute")
    if COMPLAINT.search(text):
        return res(Intent.COMPLAINT, 0.8, "complaint")
    if SI_CHANGE.search(text):
        return res(Intent.STANDING_INSTRUCTION, 0.8, "standing_instruction")
    if CREATIVE.search(text):
        return res(Intent.OFF_TOPIC, 0.8, "creative_request")
    topics = detect_topics(text)
    if asks_for_fee_reversal(text, topics) and "goodwill_reversal" not in topics:
        topics.append("goodwill_reversal")  # the answer must carry the supervisor-approval rule (FEE-007 L14-15)
    if STATEMENT_REQ.search(text) and "duplicate_statement_fee" not in topics:
        return res(Intent.STATEMENT_REQUEST, 0.75, "statement_request")
    if LIMIT_WORD.search(text) and (LIMIT_CHANGE.search(text) or LIMIT_INFO_CUE.search(text)) and \
            "limit_review" not in topics:
        if LIMIT_INFO_CUE.search(text):
            return res(Intent.LIMIT_INFO, 0.8, "limit_info")
        return res(Intent.LIMIT_INCREASE_REQUEST, 0.85, "limit_request")
    if re.search(r"\bincrease\b", text, re.I) and LIMIT_INFO_CUE.search(text) and not topics:
        return res(Intent.LIMIT_INFO, 0.6, "increase_question")
    if HUMAN_REVIEW.search(text):
        r = res(Intent.UNCLEAR_REQUEST, 0.8, "human_review_requested")
        r.wants_action = True
        return r
    if UNSUPPORTED_HINT.search(text):
        return res(Intent.UNSUPPORTED, 0.8, "uncovered_topic")
    if topics:
        return res(Intent.POLICY_INFO, 0.8, "topics", topics=topics)
    if previous is not None and previous.intent == Intent.POLICY_INFO and previous.topics and \
            FOLLOW_UP.search(text) and REFERS_BACK.search(text):
        # "And what would it be on my current balance?" asks about the previous topic, not the balance itself.
        r = res(Intent.POLICY_INFO, 0.6, "follow_up_refers_back", topics=list(previous.topics))
        r.product_mentioned = product or previous.product_mentioned
        return r
    if ACCOUNT_INFO.search(text):
        return res(Intent.ACCOUNT_INFO, 0.75, "account_info")
    if previous is not None and FOLLOW_UP.search(text) and previous.intent in (Intent.POLICY_INFO,
                                                                              Intent.ACCOUNT_INFO):
        r = res(previous.intent, 0.55, "follow_up_inherits_previous", topics=list(previous.topics))
        r.product_mentioned = product or previous.product_mentioned
        return r
    if GREETING.search(text):
        return res(Intent.GREETING, 0.9, "greeting")
    if BANKING.search(text):
        if wants_action:
            return res(Intent.UNCLEAR_REQUEST, 0.4, "banking_request_uncategorised")
        return res(Intent.UNSUPPORTED, 0.5, "banking_question_uncovered")
    return res(Intent.OFF_TOPIC, 0.6, "no_banking_context")


CONTEXT_SIGNALS = frozenset({"follow_up_refers_back", "follow_up_inherits_previous"})


def combine(rules: IntentResult, llm: IntentResult | None) -> IntentResult:
    if llm is None:
        rules.source = "rules_fallback" if rules.source == "rules" else rules.source
        return rules
    if rules.intent in SECURITY_INTENTS:
        rules.source = "security"
        return rules
    if llm.intent in SECURITY_INTENTS:
        if llm.intent == Intent.PROMPT_INJECTION or rules.confidence < STRONG_RULE:
            llm.source = "security"
            return llm
        # The model's only vote was discarded as uncorroborated, so there is no competing category: keep the
        # explicit rule match. (Live finding: qwen2.5:3b labelled "someone used my card at a shop I have never
        # been to" OTHER_CUSTOMER; counting that discarded vote as a disagreement sent a clear dispute to GENERAL.)
        rules.signals = rules.signals + [f"llm_security_uncorroborated={llm.intent}"]
        rules.source = "rules"
        return rules
    if rules.intent == llm.intent:
        merged = IntentResult(rules.intent, [t for t in dict.fromkeys(llm.topics + rules.topics) if t in TOPICS],
                              rules.wants_action or llm.wants_action, max(rules.confidence, llm.confidence),
                              llm.product_mentioned or rules.product_mentioned, ACTION_QUEUE.get(rules.intent),
                              "agreement", rules.signals + ["llm_agrees"])
        return merged
    rules_action = rules.intent in ACTION_INTENTS
    llm_action = llm.intent in ACTION_INTENTS
    if rules_action or (llm_action and rules.intent in (Intent.UNSUPPORTED, Intent.UNCLEAR_REQUEST)
                        and (rules.wants_action or llm.wants_action)):
        # The customer appears to want something done but the category is not agreed -> GENERAL.
        return IntentResult(Intent.UNCLEAR_REQUEST, [], True, 0.5, rules.product_mentioned, "GENERAL",
                            "disagreement->GENERAL",
                            rules.signals + [f"rules={rules.intent}", f"llm={llm.intent}"])
    if llm_action:
        # A side-effecting intent proposed by the model alone is never acted on.
        rules.source = "rules"
        rules.signals = rules.signals + [f"llm_action_uncorroborated={llm.intent}"]
        return rules
    if rules.confidence < STRONG_RULE and llm.confidence >= STRONG_RULE and \
            llm.intent not in (Intent.UNSUPPORTED, Intent.OFF_TOPIC, Intent.UNCLEAR_REQUEST) and \
            not CONTEXT_SIGNALS.intersection(rules.signals):
        llm.source = "llm"  # the rules were weak (fallback buckets); a confident model fills the gap
        return llm
    if CONTEXT_SIGNALS.intersection(rules.signals):
        # A follow-up resolved from the stored previous intent and topics is state, not a keyword guess; a model
        # reading the raw history must not override it. (Live finding: qwen2.5:3b turned "And what would it be
        # on my current balance?" after a late-fee question into a credit-limit answer.)
        rules.signals = rules.signals + [f"llm_overridden_by_context={llm.intent}"]
    rules.source = "rules"
    return rules
