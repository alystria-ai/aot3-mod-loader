"""The texts of the Events status row in the F9 menu, in every menu language. The English text is the key."""
from aot3_ui_language import CODES, language

_ROWS = """
up|conectado|connecté|verbunden|conectado|connesso|połączony|bağlı|tersambung|接続済み|已连接|연결됨|подключён|متصل|เชื่อมต่อแล้ว|जुड़ा है|připojeno|συνδεδεμένο
slow, the game is running (%s), retry in %ss|lento, el juego está en marcha (%s), reintento en %s s|lent, le jeu tourne (%s), nouvel essai dans %s s|langsam, das Spiel läuft (%s), neuer Versuch in %s s|lento, o jogo está rodando (%s), nova tentativa em %s s|lento, il gioco è in corso (%s), riprovo tra %s s|wolno, gra działa (%s), ponowna próba za %s s|yavaş, oyun çalışıyor (%s), %s sn sonra tekrar|lambat, game berjalan (%s), coba lagi dalam %s dtk|低速、ゲームは実行中 (%s)、%s 秒後に再試行|缓慢，游戏运行中 (%s)，%s 秒后重试|느림, 게임 실행 중(%s), %s초 후 재시도|медленно, игра запущена (%s), повтор через %s с|بطيء، اللعبة تعمل (%s)، إعادة المحاولة بعد %s ث|ช้า เกมกำลังทำงาน (%s) ลองใหม่ใน %s วินาที|धीमा, गेम चल रहा है (%s), %s सेकंड बाद फिर कोशिश|pomalé, hra běží (%s), další pokus za %s s|αργό, το παιχνίδι τρέχει (%s), νέα δοκιμή σε %s δ
NOT reachable (%s), retry in %ss|NO responde (%s), reintento en %s s|INJOIGNABLE (%s), nouvel essai dans %s s|NICHT erreichbar (%s), neuer Versuch in %s s|SEM resposta (%s), nova tentativa em %s s|NON raggiungibile (%s), riprovo tra %s s|NIE odpowiada (%s), ponowna próba za %s s|ULAŞILAMIYOR (%s), %s sn sonra tekrar|TIDAK terhubung (%s), coba lagi dalam %s dtk|接続できません (%s)、%s 秒後に再試行|无法连接 (%s)，%s 秒后重试|연결 불가(%s), %s초 후 재시도|НЕДОСТУПЕН (%s), повтор через %s с|غير متاح (%s)، إعادة المحاولة بعد %s ث|ติดต่อไม่ได้ (%s) ลองใหม่ใน %s วินาที|संपर्क नहीं (%s), %s सेकंड बाद फिर कोशिश|NEDOSTUPNÉ (%s), další pokus za %s s|ΔΕΝ αποκρίνεται (%s), νέα δοκιμή σε %s δ
Game: running, screen %s|Juego: en marcha, pantalla %s|Jeu : lancé, écran %s|Spiel: läuft, Bildschirm %s|Jogo: rodando, tela %s|Gioco: in corso, schermata %s|Gra: działa, ekran %s|Oyun: çalışıyor, ekran %s|Game: berjalan, layar %s|ゲーム: 実行中、画面 %s|游戏: 运行中，画面 %s|게임: 실행 중, 화면 %s|Игра: запущена, экран %s|اللعبة: تعمل، الشاشة %s|เกม: กำลังทำงาน หน้าจอ %s|गेम: चालू, स्क्रीन %s|Hra: běží, obrazovka %s|Παιχνίδι: ενεργό, οθόνη %s
Game: not running, screen %s|Juego: cerrado, pantalla %s|Jeu : arrêté, écran %s|Spiel: läuft nicht, Bildschirm %s|Jogo: fechado, tela %s|Gioco: chiuso, schermata %s|Gra: wyłączona, ekran %s|Oyun: çalışmıyor, ekran %s|Game: tidak berjalan, layar %s|ゲーム: 停止中、画面 %s|游戏: 未运行，画面 %s|게임: 꺼짐, 화면 %s|Игра: не запущена, экран %s|اللعبة: متوقفة، الشاشة %s|เกม: ไม่ทำงาน หน้าจอ %s|गेम: बंद, स्क्रीन %s|Hra: neběží, obrazovka %s|Παιχνίδι: κλειστό, οθόνη %s
Area: %s|Zona: %s|Zone : %s|Gebiet: %s|Área: %s|Zona: %s|Obszar: %s|Bölge: %s|Area: %s|エリア: %s|区域: %s|지역: %s|Местность: %s|المنطقة: %s|พื้นที่: %s|इलाका: %s|Oblast: %s|Περιοχή: %s
Objective: %s|Objetivo: %s|Objectif : %s|Ziel: %s|Objetivo: %s|Obiettivo: %s|Cel: %s|Hedef: %s|Tujuan: %s|目標: %s|目标: %s|목표: %s|Цель: %s|الهدف: %s|เป้าหมาย: %s|लक्ष्य: %s|Cíl: %s|Στόχος: %s
unknown|desconocido|inconnu|unbekannt|desconhecido|sconosciuto|nieznane|bilinmiyor|tidak diketahui|不明|未知|알 수 없음|неизвестно|غير معروف|ไม่ทราบ|अज्ञात|neznámé|άγνωστο
Calm: %s|Calma: %s|Calme : %s|Ruhe: %s|Calma: %s|Calma: %s|Spokój: %s|Sakinlik: %s|Tenang: %s|平穏: %s|平静: %s|평온: %s|Спокойствие: %s|هدوء: %s|สงบ: %s|शांति: %s|Klid: %s|Ηρεμία: %s
Battle: %s|Combate: %s|Combat : %s|Kampf: %s|Combate: %s|Battaglia: %s|Walka: %s|Savaş: %s|Pertempuran: %s|戦闘: %s|战斗: %s|전투: %s|Бой: %s|المعركة: %s|การต่อสู้: %s|लड़ाई: %s|Boj: %s|Μάχη: %s
yes|sí|oui|ja|sim|sì|tak|evet|ya|はい|是|예|да|نعم|ใช่|हाँ|ano|ναι
no|no|non|nein|não|no|nie|hayır|tidak|いいえ|否|아니요|нет|لا|ไม่|नहीं|ne|όχι
yes (%s)|sí (%s)|oui (%s)|ja (%s)|sim (%s)|sì (%s)|tak (%s)|evet (%s)|ya (%s)|はい (%s)|是 (%s)|예(%s)|да (%s)|نعم (%s)|ใช่ (%s)|हाँ (%s)|ano (%s)|ναι (%s)
Squad: %s|Escuadrón: %s|Escouade : %s|Trupp: %s|Esquadrão: %s|Squadra: %s|Drużyna: %s|Ekip: %s|Regu: %s|部隊: %s|小队: %s|분대: %s|Отряд: %s|الفرقة: %s|หน่วย: %s|दस्ता: %s|Oddíl: %s|Ομάδα: %s
none|ninguno|aucune|keiner|nenhum|nessuna|brak|yok|tidak ada|なし|无|없음|нет|لا أحد|ไม่มี|कोई नहीं|žádný|καμία
Events so far: %d, subscribers: %d|Eventos hasta ahora: %d, suscriptores: %d|Événements : %d, abonnés : %d|Ereignisse bisher: %d, Abonnenten: %d|Eventos até agora: %d, assinantes: %d|Eventi finora: %d, iscritti: %d|Zdarzenia: %d, subskrybenci: %d|Şu ana kadar olay: %d, abone: %d|Peristiwa sejauh ini: %d, pelanggan: %d|これまでのイベント: %d、購読: %d|目前事件: %d，订阅者: %d|지금까지 이벤트: %d, 구독자: %d|Событий: %d, подписчиков: %d|الأحداث حتى الآن: %d، المشتركون: %d|เหตุการณ์ถึงตอนนี้: %d ผู้รับ: %d|अब तक घटनाएँ: %d, सदस्य: %d|Události: %d, odběratelé: %d|Συμβάντα ως τώρα: %d, συνδρομητές: %d
"""
STRINGS = {r[0]: dict(zip(CODES, r)) for r in (line.split("|") for line in _ROWS.strip().splitlines())}


def tr(text):
    entry = STRINGS.get(text)
    return entry.get(language(), text) if entry else text
