"""T2 fixture: 500 benign Unicode messages (accents, CJK, emoji) that must round-trip with no reasons."""

import random
import unicodedata

ACCENTED = [
    "Le café est fermé jusqu'à jeudi, désolé.",
    "¿Podemos mover la reunión al miércoles? Gracias, José.",
    "Grüße aus München, die Übergabe ist für Freitag geplant.",
    "Tôi sẽ gửi bản báo cáo vào ngày mai.",
    "Zażółć gęślą jaźń — testujemy polskie znaki.",
    "Ça marche, on se voit à l'apéro après la démo.",
    "Søren og Åse har sendt filene til Ærø.",
    "Coração, ação e informação: revisão concluída.",
    "naïve résumé coöperate façade",
    "Þórður sendi skjölin í gær.",
    "Ελπίζω να είστε καλά, τα λέμε αύριο.",
    "Привет! Отчёт будет готов к пятнице.",
    "Şimdi toplantıdayım, sonra ararım.",
    "Dobrý den, posílám přílohu s fakturou.",
]

CJK = [
    "明日の会議は十時からです。資料を共有します。",
    "这个功能下周上线，请大家帮忙测试一下。",
    "회의록을 공유드립니다. 확인 부탁드립니다.",
    "了解しました！よろしくお願いします。",
    "代码已经合并到主分支了。",
    "週末はゆっくり休んでください。",
    "새로운 버전이 배포되었습니다.",
    "請在週五之前回覆，謝謝。",
    "東京駅で待ち合わせしましょう。",
    "葛\U000E0100飾区のオフィスに届きました。",
]

ARABIC_INDIC = [
    "می‌خواهم فردا بیایم.",
    "شكراً لك على المساعدة.",
    "क्या आप कल मीटिंग में आ सकते हैं?",
    "नमस्ते, फ़ाइल भेज दी है।",
]

EMOJI = [
    "🎉", "👍", "🚀", "❤️", "🔥", "😂", "🙏", "✅", "👀", "💯",
    "👩🏽‍💻", "👨‍👩‍👧‍👦", "🏳️‍🌈", "❤️‍🔥", "🧑🏿‍🚀",
    "👍🏻", "👋🏾", "🇯🇵", "🇫🇷", "🇺🇸", "1️⃣", "#️⃣", "☺︎", "✈️", "☕",
    "🏴\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F",
    "🏴\U000E0067\U000E0062\U000E0077\U000E006C\U000E0073\U000E007F",
    "🤷‍♀️", "🙆🏼‍♂️",
]

LATIN = [
    "Shipping the fix now",
    "lgtm, merging after CI",
    "can someone grab lunch orders",
    "the dashboard is back up",
    "great demo today team",
    "PR is ready for review",
    "standup moved to 10:30",
    "thanks for jumping on that",
]


def samples(n: int = 500, seed: int = 20261123) -> list[str]:
    rng = random.Random(seed)
    pools = [ACCENTED, CJK, ARABIC_INDIC, LATIN]
    out: list[str] = []
    while len(out) < n:
        parts = [rng.choice(rng.choice(pools))]
        for _ in range(rng.randint(0, 2)):
            parts.append(rng.choice(EMOJI))
        if rng.random() < 0.4:
            parts.append(rng.choice(rng.choice(pools)))
        rng.shuffle(parts)
        text = " ".join(parts)
        out.append(unicodedata.normalize("NFC", text))
    return out
