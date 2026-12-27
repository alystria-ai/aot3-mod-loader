"""The texts of the Hotkeys status row in the F9 menu, in every menu language. The English text is the key."""
from aot3_ui_language import CODES, language

MANY = "%d actions from %d mods. Press Open below to change them."
_ROWS = """
%d actions from %d mods. Press Open below to change them.|Acciones: %d, mods: %d. Pulsa Abrir abajo para cambiarlas.|Actions : %d, mods : %d. Appuie sur Ouvrir ci-dessous pour les changer.|Aktionen: %d, Mods: %d. Zum Ändern unten auf Öffnen drücken.|Ações: %d, mods: %d. Pressione Abrir abaixo para mudar.|Azioni: %d, mod: %d. Premi Apri qui sotto per cambiarle.|Akcje: %d, mody: %d. Naciśnij Otwórz poniżej, aby je zmienić.|Eylem: %d, mod: %d. Değiştirmek için aşağıdaki Aç düğmesine bas.|Aksi: %d, mod: %d. Tekan Buka di bawah untuk mengubahnya.|アクション%d件、MOD %d件。変更は下のボタンから行えます。|操作 %d 个，模组 %d 个。按下方的“打开”进行更改。|동작 %d개, 모드 %d개. 바꾸려면 아래의 열기를 누르세요.|Действий: %d, модов: %d. Чтобы изменить, нажмите Открыть ниже.|الإجراءات: %d، المودات: %d. اضغط فتح في الأسفل لتغييرها.|การกระทำ %d รายการ จาก %d ม็อด กดเปิดด้านล่างเพื่อเปลี่ยน|क्रियाएं: %d, मॉड: %d। बदलने के लिए नीचे खोलें दबाएं।|Akce: %d, mody: %d. Změníš je tlačítkem Otevřít níže.|Ενέργειες: %d, mod: %d. Πάτησε Άνοιγμα παρακάτω για αλλαγή.
keyboard %s|teclado %s|clavier %s|Tastatur %s|teclado %s|tastiera %s|klawiatura %s|klavye %s|keyboard %s|キーボード %s|键盘 %s|키보드 %s|клавиатура %s|لوحة المفاتيح %s|คีย์บอร์ด %s|कीबोर्ड %s|klávesnice %s|πληκτρολόγιο %s
controller %s|mando %s|manette %s|Controller %s|controle %s|controller %s|kontroler %s|oyun kolu %s|kontroler %s|コントローラー %s|手柄 %s|컨트롤러 %s|геймпад %s|يد التحكم %s|จอย %s|कंट्रोलर %s|ovladač %s|χειριστήριο %s
no key set|sin tecla|aucune touche|keine Taste|sem tecla|nessun tasto|brak klawisza|tuş atanmamış|tombol belum diatur|キー未設定|未设置按键|키 없음|клавиша не задана|لم يحدد مفتاح|ยังไม่ได้ตั้งปุ่ม|कोई कुंजी सेट नहीं|bez klávesy|χωρίς πλήκτρο
"""
STRINGS = {r[0]: dict(zip(CODES, r)) for r in (line.split("|") for line in _ROWS.strip().splitlines())}


def tr(text):
    entry = STRINGS.get(text)
    return entry.get(language(), text) if entry else text
