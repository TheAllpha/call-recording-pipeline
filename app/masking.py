"""Transkriptlerdeki kişisel verileri gizler (sadece kurallarla, dışarıya hiçbir şey gönderilmez).

Gizlenenler: e-posta, telefon, IBAN, kart no, kimlik no, rakamla/kelimeyle söylenen uzun sayılar, kişi adları.
Kişi adları için bilinen sınır: Whisper isimleri bozabiliyor ("Tuna Avcı" -> "Tunavcu"); bu yüzden
isimleri "Bey/Hanım", "adım/ismim" ve "adınızı/soyadınızı alabilir miyim?" sonrası cevaptan öğrenip
aynı kayıttaki tüm geçişlerini gizliyoruz. Bu %100 değildir; DECISIONS.md'de açıkça yazılacak.
"""
import re

NAME_TAG = "[İSİM]"
EMAIL_TAG = "[E-POSTA]"
PHONE_TAG = "[TELEFON]"
IBAN_TAG = "[IBAN]"
CARD_TAG = "[KART]"
ID_TAG = "[KİMLİK]"
NUMBER_TAG = "[NUMARA]"

CAP = "A-ZÇĞİÖŞÜ"

# "Bey/Hanım"dan önce gelse bile isim olmayan kelimeler (cümle başı kelimeleri)
NOT_NAMES = {
    "merhaba", "teşekkürler", "teşekkür", "anladım", "rica", "tamam", "elbette", "evet",
    "hayır", "sayın", "tabi", "tabii", "haklısınız", "peki", "iyi", "günaydın", "size",
    "yani", "şimdi", "ama", "bir", "defne", "doğru", "buyurun", "yok",
}

# Asistan "adınızı ve soyadınızı alabilir miyim?", "soyadınızı alabilir miyim?", "adınız nedir?" diye
# sorunca, hemen ardından gelen cevap isimdir. Whisper bazen "soy adınızı" diye ayrı yazıyor.
_NAME_WORD = r"(?:[Aa]d|[İi]sim|[Ss]oy\s?ad)(?:ı|ın|ınız|ınızı|iniz|inizi)?(?!\w)"
_NAME_QUESTION = re.compile(
    rf"(?<!\w){_NAME_WORD}(?:\s+ve\s+{_NAME_WORD})?[^.?!]{{0,30}}?"
    r"(?:alabilir|öğrenebilir|söyler|paylaşır|nedir)[^.?!]*[.?!]"
)
# İsim cevabında isim olmayan sık kelimeler (gün/saat kelimeleri de burada: analiz için lazım, gizlenmemeli)
ANSWER_STOP = NOT_NAMES | {
    "benim", "adım", "ismim", "soyadım", "ederim", "ederiz", "olun", "tabii", "tabi", "ben",
    "bilmiyorum", "şey", "nasıl", "neden", "tekrar", "olarak", "için", "var", "sağ", "değil",
    "bugün", "yarın", "sabah", "akşam", "öğle", "öğleden", "sonra", "saat", "pazartesi", "salı",
    "çarşamba", "perşembe", "cuma", "cumartesi", "pazar", "haftaya", "gelecek", "bu",
}

_TLD = r"(?:com\.tr|org\.tr|net\.tr|edu\.tr|com|net|org|ai|io|co|tr|info|biz)"
_DOMAIN = rf"[\w\-]+(?:\.[\w\-]+)*\.{_TLD}\b"

_EMAIL_REAL = re.compile(r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
# Whisper "@" işaretini "et" ya da "at" diye yazıyor: "Kerem et ornek.com"
_AT_DOMAIN = re.compile(rf"(?<!\S)(?:et|at)\s+{_DOMAIN}", re.I)
# "@" kelimeye yapışmış hâli: "Yunuset Ornek.com"
_FUSED_EMAIL = re.compile(rf"(?<!\w)\w+(?:et|at)\s+{_DOMAIN}", re.I)

_IBAN = re.compile(r"(?<!\w)TR\s?\d{2}(?:\s?\d{4}){5}\s?\d{2}(?!\d)", re.I)
_CARD = re.compile(r"(?<!\d)(?:\d[ \-]?){12,18}\d(?!\d)")
_PHONE = re.compile(
    r"(?<![\d])(?:\+?90[\s\-]?|0)?\(?[2-5]\d{2}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}(?!\d)"
)
_TC_ID = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")

_NUM_WORDS = (
    "sıfır|bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|yirmi|otuz|kırk|elli|altmış|yetmiş|seksen|doksan|yüz"
)
# Arka arkaya 7+ sayı kelimesi = büyük ihtimalle telefon/kart/kimlik numarası okunuyor
_SPOKEN_NUMBER = re.compile(rf"(?<!\w)(?:(?:{_NUM_WORDS})(?!\w)[\s,\-]*){{7,}}", re.I)

_NAME_BEFORE_TITLE = re.compile(rf"((?:[{CAP}][\w'’]*\s+){{1,3}})(?:Bey|Hanım|Hanim)(?!\w)")
_NAME_BEFORE_ADIM = re.compile(rf"((?:[{CAP}][\w'’]*\s+){{1,3}})(?:adım|ismim)(?!\w)")
_NAME_AFTER_ADIM = re.compile(rf"(?<!\w)(?:[Aa]dım|[İi]smim)\s+((?:[{CAP}][\w'’]*\s*){{1,3}})")


def _mask_spoken_emails(text: str) -> str:
    """'<isim ve rakamlar> et <alan adı>' kalıbını bulur, geriye doğru isim benzeri kelimeleri de alır."""
    spans = []
    for m in _AT_DOMAIN.finditer(text):
        start = m.start()
        for tok in reversed(list(re.finditer(r"\S+", text[:start]))[-4:]):
            word = tok.group()
            if re.fullmatch(rf"[{CAP}][\w\-']*|\d+", word):
                start = tok.start()
            else:
                break
        spans.append((start, m.end()))
    for s, e in reversed(spans):
        text = text[:s] + EMAIL_TAG + text[e:]
    return text


def _name_candidates_from_sentences(tail: str) -> list:
    """Sorudan hemen sonraki ilk 2 tam cümleye bakar (en fazla 5 kelimelik cevap)."""
    for sentence in re.findall(r"[^.?!]+[.?!]", tail)[:2]:
        words = re.findall(r"[\w'’]+", sentence)
        if not 1 <= len(words) <= 5:
            return []
        cands = []
        for w in words:
            w = re.split(r"['’]", w)[0]
            if len(w) >= 3 and w.lower() not in ANSWER_STOP:
                # büyük harfli kelimeyi her zaman, küçük harfliyi sadece 2 kelimelik cevapta al
                if w[0].isupper() or len(words) <= 2:
                    cands.append(w)
        if cands:
            return cands
    return []


def _name_candidates_leading_caps(tail: str) -> list:
    """Noktalama olmayan uzun cevaplar için: baştaki büyük harfli kelime dizisini alır."""
    cands, seen = [], set()
    for tok in re.findall(r"[\w'’]+|[.?!]", tail):
        word = re.split(r"['’]", tok)[0]
        if word.lower() in ANSWER_STOP and not cands:
            continue  # baştaki dolgu kelimelerini ("Evet", "tabii") atla
        if (
            len(word) >= 3 and word[0].isupper() and word.lower() not in ANSWER_STOP
            and word.lower() not in seen and len(cands) < 6
        ):
            cands.append(word)
            seen.add(word.lower())
        else:
            break  # küçük harf, noktalama, tekrar ya da durdurma kelimesi: isim bitti
    return cands


def _learn_names(text: str) -> set:
    found = set()
    for pattern in (_NAME_BEFORE_TITLE, _NAME_BEFORE_ADIM, _NAME_AFTER_ADIM):
        for m in pattern.finditer(text):
            for word in re.findall(r"[\w'’]+", m.group(1)):
                word = re.split(r"['’]", word)[0]
                if len(word) >= 3 and word.lower() not in NOT_NAMES:
                    found.add(word)
    for q in _NAME_QUESTION.finditer(text):
        # "Şirketinizin adını öğrenebilir miyim?" şirket adı sorusudur, kişi adı değil
        before = re.split(r"[.?!]", text[max(0, q.start() - 30): q.start()])[-1]
        if "irket" in before:
            continue
        tail = text[q.end(): q.end() + 120]
        found.update(_name_candidates_from_sentences(tail) or _name_candidates_leading_caps(tail))
    return found


def mask_text(text: str) -> str:
    names = _learn_names(text)

    text = _IBAN.sub(IBAN_TAG, text)
    text = _EMAIL_REAL.sub(EMAIL_TAG, text)
    text = _mask_spoken_emails(text)
    text = _FUSED_EMAIL.sub(EMAIL_TAG, text)
    text = _CARD.sub(CARD_TAG, text)
    text = _PHONE.sub(PHONE_TAG, text)
    text = _TC_ID.sub(ID_TAG, text)
    text = _SPOKEN_NUMBER.sub(NUMBER_TAG + " ", text)

    for name in sorted(names, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}\w*", NAME_TAG, text, flags=re.I)
    # "[İSİM] [İSİM]" -> "[İSİM]"
    tag = re.escape(NAME_TAG)
    text = re.sub(rf"{tag}(?:\s*{tag})+", NAME_TAG, text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([.,?!;:])", r"\1", text)  # "[İSİM] ." -> "[İSİM]."
    return text.strip()