"""Pattern linguistici e lessico per l'analisi dell'intento di scrittura vs lettura."""

from __future__ import annotations

import re
from typing import Set, Tuple

from _internal.vibe_sprint_router.constants_core import _READ_ONLY_ROLES


_NEGATION_TOKENS: Set[str] = {
    "non",
    "senza",
    "né",
    "mai",
    "vietato",
    "evita",
    "evitando",
    "nessuna",
    "nessun",
    "nessuno",
    "niente",
    "nulla",
}
_ADVERSATIVE_TOKENS: Set[str] = {
    "ma",
    "però",
    "pero",
    "bensì",
    "bensi",
    "invece",
}
_DEONTIC_MODAL_TOKENS: Set[str] = {
    "dobbiamo",
    "dovremo",
    "bisogna",
    "occorre",
    "serve",
    "servono",
    "servirà",
    "servira",
    "vorrei",
    "devi",
}
_ITALIAN_NOUN_DETERMINERS: Set[str] = {
    "il", "lo", "la", "i", "gli", "le", "l",
    "un", "uno", "una",
    "del", "dello", "della", "dei", "degli", "delle", "dell",
    "al", "allo", "alla", "ai", "agli", "alle", "all",
    "dal", "dallo", "dalla", "dai", "dagli", "dalle", "dall",
    "nel", "nello", "nella", "nei", "negli", "nelle", "nell",
    "sul", "sullo", "sulla", "sui", "sugli", "sulle", "sull",
    "questo", "questa", "questi", "queste",
    "quello", "quella", "quelli", "quelle", "quel",
    "ogni", "qualche", "tale", "tali", "eventuale", "eventuali", "ultima", "ultimo",
}
_LIGHT_EXEC_VERBS: Set[str] = {
    "fai",
    "fare",
    "applica",
    "applicare",
    "apporta",
    "apportare",
    "effettua",
    "effettuare",
    "esegui",
    "eseguire",
}
_ANALYTICAL_AUDIT_HEADS: Set[str] = {
    "analizza",
    "analizzare",
    "analisi",
    "audit",
    "verifica",
    "verificare",
    "controlla",
    "controllare",
    "controllo",
    "valuta",
    "valutare",
    "valutazione",
    "ispeziona",
    "ispezionare",
    "ispezione",
    "esamina",
    "esaminare",
    "individua",
    "individuare",
    "rileva",
    "rilevare",
    "trova",
    "trovare",
    "cerca",
    "cercare",
    "review",
}
_SUBORDINATE_WH_TOKENS: Set[str] = {
    "perché",
    "perche",
    "dove",
    "come",
    "quando",
    "cosa",
    "chi",
    "quale",
    "quali",
    "quanto",
    "quanti",
    "se",
    "mentre",
}
_COORDINATED_IMPERATIVE_PREFIX_TOKENS: Set[str] = {
    "e",
    "ed",
    "poi",
    "inoltre",
    "quindi",
    "ora",
    "adesso",
    "subito",
    "dopo",
}
_WORD_TOKEN_RE = re.compile(r"[a-z0-9_àèéìòù]+")
_NEG_TOKEN_RE = re.compile(r"[a-z0-9_àèéìòù]+|,")
_EXPLANATORY_CLAUSE_START_RE = re.compile(
    r"^(?:spiega|dimmi|illustra|descrivi|perch[eé]|dove|come\s+funziona|come\s+avviene|cosa\s+fa|cosa\s+succede|quali\b|quale\b|chi\b|quando\b)",
    re.IGNORECASE,
)
_DOS_DEL_ARG_TAIL = (
    r"(?:(?:/[qfsap]\b\s*)+"
    r"|[\"']?[a-zA-Z]:\\[^\s\"']+"
    r"|[\"']?(?:\.\.?\\)?[\w\-.]*\\[\w\-.\\*]+"
    r"|[\"']?[\w\-*]+\.[a-zA-Z0-9*]{1,8}(?=\s|$|[;&|\"']))"
)
_DOS_DEL_AT_START_RE = re.compile(rf"^del\s+{_DOS_DEL_ARG_TAIL}", re.IGNORECASE)
_DOS_DEL_AFTER_SEP_RE = re.compile(
    rf"(?:[;&|`\n]|\bcmd(?:\.exe)?\s+/c\s+)\s*del\s+{_DOS_DEL_ARG_TAIL}",
    re.IGNORECASE,
)
_DESTRUCTIVE_SHELL_CMD_RE = re.compile(
    r"(?:\brm\s+-[rf]{1,2}\b|\bremove-item\b|\brmdir\s+/s\b|\bdrop\s+(?:table|database)\b|\bdelete\s+from\b)",
    re.IGNORECASE,
)
_VERB_CONJ_TAIL = r"(?:re|ere|e|rò|rai|rà|remo|rete|ranno|ò|ai|à|emo|ete|anno|iamo|iate|ino|ano|r?(?:lo|la|li|le|ne|ci|vi))?\b"
_WRITE_ROOT_GROUPS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("implement", ("implementa", "implementi", "implementer")),
    ("svilupp", ("sviluppa", "sviluppi", "svilupper")),
    ("refactor", ("refactoring", "refactor")),
    ("modific", ("modifica", "modifichi", "modificher")),
    ("applic", ("applica", "applichi", "applicher")),
    ("miglior", ("migliora", "migliori", "migliorer")),
    ("risolv", ("risolvi", "risolva", "risolver", "risolv")),
    ("apport", ("apporta", "apporti", "apporter")),
    ("forgia", ("forgia",)),
    ("crea", ("crea",)),
    ("crei", ("crei",)),
    ("creer", ("creer",)),
    ("sincronizz", ("sincronizza", "sincronizzi")),
    ("alline", ("allinea", "allinei")),
    ("progett", ("progetta", "progetti")),
    ("aggiorn", ("aggiorna", "aggiorni", "aggiorner")),
    ("aggiung", ("aggiungi", "aggiunga", "aggiunger", "aggiung")),
    ("scriv", ("scrivi", "scriva", "scriver", "scriv")),
    ("corregg", ("correggi", "corregga", "corregger", "corregg")),
    ("sistem", ("sistema", "sistemi", "sistemer")),
    ("cancell", ("cancella",)),
    ("elimin", ("elimina",)),
    ("rimuov", ("rimuovi", "rimuov", "rimuover")),
    ("sovrascriv", ("sovrascrivi", "sovrascriv", "sovrascriver")),
    ("accorp", ("accorpa", "accorpi", "accorper")),
    ("aggiust", ("aggiusta", "aggiusti", "aggiuster")),
    ("modernizz", ("modernizza", "modernizzi")),
    ("snell", ("snellisci", "snellisc", "snellir")),
    ("ridu", ("riduci", "riduca", "ridur", "ridurr")),
    ("fix", ("fix", "fixa", "fixi")),
    ("spost", ("sposta", "sposti", "sposter")),
    ("rinomin", ("rinomina", "rinomini", "rinominer")),
    ("rifattorizz", ("rifattorizza", "rifattorizzi")),
    ("decompon", ("decomponi", "decomponga", "decompor")),
    ("certific", ("certifica", "certifichi")),
    ("inser", ("inseri", "inserisci", "inserisca", "inserir")),
    ("realizz", ("realizza", "realizzi", "realizzer")),
    ("integr", ("integra", "integri", "integrer")),
    ("configur", ("configura", "configuri", "configurer")),
    ("impost", ("imposta", "imposti", "imposter")),
    ("predispon", ("predisponi", "predisponga", "predispon")),
    ("predispor", ("predisporr", "predispor")),
    ("puli", ("pulisc", "pulir", "ripulisc", "ripulir")),
    ("bonific", ("bonifica", "bonifichi", "bonificher")),
    ("cleans", ("cleans", "cleanse")),
    ("sfolt", ("sfoltisc", "sfoltir")),
    ("consolid", ("consolida", "consolidi", "consolider")),
    ("unific", ("unifica", "unifichi", "unificher")),
    ("gener", ("genera", "generi", "generer", "generiam")),
    ("migr", ("migra", "migri", "migrer")),
)
_WRITE_ROOT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple(
    (
        root,
        re.compile(
            rf"\b(?:{'|'.join(re.escape(st) for st in stems)}){_VERB_CONJ_TAIL}"
        ),
    )
    for root, stems in _WRITE_ROOT_GROUPS
) + (
    (
        "ottimizz",
        re.compile(
            rf"\b(?:ottimizza|ottimizzi|ottimizzer){_VERB_CONJ_TAIL}"
            r"(?!\s+con\s+analisi\s+(?:approfondita|multi-livello)\b)"
        ),
    ),
)
_ACTIONABLE_WRITE_NOUN_RE = re.compile(
    r"\b(?:snelliment[oi]|ottimizzazion[ei]|migliori[ae]|migliorament[oi]|"
    r"correzion[ei]|modific(?:a|he)|pulizia|bonifica|refactoring|rifattorizzazione|"
    r"rimozione|eliminazione|nuovo\s+checkpoint|aggiornamento)\b",
    re.IGNORECASE,
)
_WRITE_IDIOM_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "basi",
        re.compile(
            r"\b(?:mett(?:ere|i|iamo|ete|a|ano)|gett(?:are|a|i|iamo|ate|ino)|"
            r"(?:mett|gett)er(?:[oòà]|emo|ete|anno))"
            r"\s+(?:anche\s+|qui\s+)?(?:le|delle)\s+basi\b"
        ),
    ),
    (
        "in piedi",
        re.compile(
            r"\bmett(?:ere|i|iamo|ete|a|ano|er(?:[oòà]|emo|ete|anno))\s+in\s+piedi\b"
        ),
    ),
    (
        "servir",
        re.compile(
            r"\bservir[àa]\b(?:\s+[a-z0-9_àèéìòù'-]+){0,4}\s+"
            r"(?:pagin[ae]|sezion[ei]|server|modul[oi])\b"
        ),
    ),
    (
        "liber",
        re.compile(
            r"\bliber[oa]\s+di\b(?!\s+(?:analizz|spieg|legg|verific|controll|esamin|ispezion|valut)\w*\b)"
        ),
    ),
    (
        "puoi",
        re.compile(
            r"\bpuoi\s+(?:anche\s+|pure\s+|subito\s+|tranquillamente\s+)?"
            r"(?:far(?:lo|la|li|le)|procedere|applicar\w*|corregger\w*|ottimizzar\w*|"
            r"modificar\w*|implementar\w*|migliorar\w*|risolver\w*|sistemar\w*|"
            r"apportar\w*|scriver\w*|aggiunger\w*|rimuover\w*|ridur\w*|eseguir\w*)\b"
        ),
    ),
)
_FAST_NOUN_DET_SUFFIXES: Tuple[str, ...] = (
    " il ", " lo ", " la ", " i ", " gli ", " le ", " l'",
    " un ", " uno ", " una ",
    " del ", " dello ", " della ", " dei ", " degli ", " delle ", " dell'",
    " al ", " dal ", " nel ", " sul ",
)
_ROLE_CONFLICT_WRITE_RE = re.compile(
    r"(applica(?:re)? la soluzione|crea un test|salva tutti i risultati|src_app/)",
    re.IGNORECASE,
)
_SINGLE_OPERA_RE = re.compile(r"Opera come\s+([^\n\.]+)", re.IGNORECASE)
_READ_ONLY_ROLES_LOWER: Tuple[Tuple[str, str], ...] = tuple(
    (r, r.lower()) for r in _READ_ONLY_ROLES
)
