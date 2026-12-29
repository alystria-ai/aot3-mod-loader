"""The texts of the Hotkeys status row in the F9 menu, in every menu language. The English text is the key."""
from aot3_ui_language import CODES, language

MANY = "%d actions from %d mods. Press Open below to change them."
_ROWS = """
%d actions from %d mods. Press Open below to change them.|Acciones: %d, mods: %d. Pulsa Abrir abajo para cambiarlas.|Actions : %d, mods : %d. Appuie sur Ouvrir ci-dessous pour les changer.|Aktionen: %d, Mods: %d. Zum Ändern unten auf Öffnen drücken.|Ações: %d, mods: %d. Pressione Abrir abaixo para mudar.|Azioni: %d, mod: %d. Premi Apri qui sotto per cambiarle.|Akcje: %d, mody: %d. Naciśnij Otwórz poniżej, aby je zmienić.|Eylem: %d, mod: %d. Değiştirmek için aşağıdaki Aç düğmesine bas.|Aksi: %d, mod: %d. Tekan Buka di bawah untuk mengubahnya.|アクション%d件、MOD %d件。変更は下のボタンから行えます。|操作 %d 个，模组 %d 个。按下方的“打开”进行更改。|동작 %d개, 모드 %d개. 바꾸려면 아래의 열기를 누르세요.|Действий: %d, модов: %d. Чтобы изменить, нажмите Открыть ниже.|الإجراءات: %d، المودات: %d. اضغط فتح في الأسفل لتغييرها.|การกระทำ %d รายการ จาก %d ม็อด กดเปิดด้านล่างเพื่อเปลี่ยน|क्रियाएं: %d, मॉड: %d। बदलने के लिए नीचे खोलें दबाएं।|Akce: %d, mody: %d. Změníš je tlačítkem Otevřít níže.|Ενέργειες: %d, mod: %d. Πάτησε Άνοιγμα παρακάτω για αλλαγή.
keyboard %s|teclado %s|clavier %s|Tastatur %s|teclado %s|tastiera %s|klawiatura %s|klavye %s|keyboard %s|キーボード %s|键盘 %s|키보드 %s|клавиатура %s|لوحة المفاتيح %s|คีย์บอร์ด %s|कीबोर्ड %s|klávesnice %s|πληκτρολόγιο %s
controller %s|mando %s|manette %s|Controller %s|controle %s|controller %s|kontroler %s|oyun kolu %s|kontroler %s|コントローラー %s|手柄 %s|컨트롤러 %s|геймпад %s|يد التحكم %s|จอย %s|कंट्रोलर %s|ovladač %s|χειριστήριο %s
no key set|sin tecla|aucune touche|keine Taste|sem tecla|nessun tasto|brak klawisza|tuş atanmamış|tombol belum diatur|キー未設定|未设置按键|키 없음|клавиша не задана|لم يحدد مفتاح|ยังไม่ได้ตั้งปุ่ม|कोई कुंजी सेट नहीं|bez klávesy|χωρίς πλήκτρο
More keys (none set)|Más teclas (sin asignar)|Autres touches (non définies)|Weitere Tasten (keine gesetzt)|Mais teclas (nenhuma definida)|Altri tasti (nessuno impostato)|Więcej klawiszy (nieustawione)|Diğer tuşlar (atanmamış)|Tombol lain (belum diatur)|その他のキー（未設定）|更多按键（未设置）|더 많은 키(설정 안 됨)|Другие клавиши (не заданы)|مفاتيح أخرى (غير محددة)|ปุ่มเพิ่มเติม (ยังไม่ได้ตั้ง)|और कुंजियाँ (सेट नहीं)|Další klávesy (nenastavené)|Περισσότερα πλήκτρα (χωρίς ορισμό)
More keys|Más teclas|Autres touches|Weitere Tasten|Mais teclas|Altri tasti|Więcej klawiszy|Diğer tuşlar|Tombol lain|その他のキー|更多按键|더 많은 키|Другие клавиши|مفاتيح أخرى|ปุ่มเพิ่มเติม|और कुंजियाँ|Další klávesy|Περισσότερα πλήκτρα
%s is also used for "%s", so nothing is set here. Pick another key.|%s también se usa para "%s", así que aquí no hay nada asignado. Elige otra tecla.|%s sert déjà à « %s », rien n'est donc défini ici. Choisis une autre touche.|%s wird auch für "%s" benutzt, darum ist hier nichts gesetzt. Wähle eine andere Taste.|%s também é usada para "%s", então nada está definido aqui. Escolha outra tecla.|%s è usato anche per "%s", quindi qui non c'è nulla. Scegli un altro tasto.|%s jest też używany do „%s”, więc tu nic nie ustawiono. Wybierz inny klawisz.|%s, "%s" için de kullanılıyor, bu yüzden burada bir şey atanmadı. Başka bir tuş seç.|%s juga dipakai untuk "%s", jadi di sini belum ada yang diatur. Pilih tombol lain.|%s は「%s」にも使われているため、ここは未設定です。別のキーを選んでください。|%s 已用于“%s”，因此这里未设置。请选择其他按键。|%s 키는 "%s"에도 쓰이므로 여기에는 설정되지 않았습니다. 다른 키를 고르세요.|%s уже используется для «%s», поэтому здесь ничего не задано. Выберите другую клавишу.|%s مستخدم أيضًا من أجل "%s"، لذلك لم يُحدد شيء هنا. اختر مفتاحًا آخر.|%s ใช้กับ "%s" อยู่แล้ว ที่นี่จึงยังไม่ได้ตั้งค่า เลือกปุ่มอื่น|%s "%s" के लिए भी इस्तेमाल होता है, इसलिए यहाँ कुछ सेट नहीं है। कोई और कुंजी चुनें।|%s se používá i pro „%s“, proto tu není nic nastaveno. Vyber jinou klávesu.|Το %s χρησιμοποιείται και για «%s», γι' αυτό εδώ δεν ορίστηκε κάτι. Διάλεξε άλλο πλήκτρο.
"%s" cannot be used here. Pick another key.|"%s" no se puede usar aquí. Elige otra tecla.|« %s » ne peut pas servir ici. Choisis une autre touche.|"%s" geht hier nicht. Wähle eine andere Taste.|"%s" não pode ser usada aqui. Escolha outra tecla.|"%s" non si può usare qui. Scegli un altro tasto.|„%s” nie może być tu użyty. Wybierz inny klawisz.|"%s" burada kullanılamaz. Başka bir tuş seç.|"%s" tidak bisa dipakai di sini. Pilih tombol lain.|「%s」はここでは使えません。別のキーを選んでください。|“%s”不能用在这里。请选择其他按键。|"%s"은(는) 여기에 쓸 수 없습니다. 다른 키를 고르세요.|«%s» здесь использовать нельзя. Выберите другую клавишу.|لا يمكن استخدام "%s" هنا. اختر مفتاحًا آخر.|ใช้ "%s" ที่นี่ไม่ได้ เลือกปุ่มอื่น|"%s" यहाँ इस्तेमाल नहीं हो सकता। कोई और कुंजी चुनें।|„%s“ tu použít nejde. Vyber jinou klávesu.|Το «%s» δεν μπορεί να χρησιμοποιηθεί εδώ. Διάλεξε άλλο πλήκτρο.
"""
STRINGS = {r[0]: dict(zip(CODES, r)) for r in (line.split("|") for line in _ROWS.strip().splitlines())}


def tr(text):
    entry = STRINGS.get(text)
    return entry.get(language(), text) if entry else text


def note(rec, used_for):
    """Why an action is without its key, in the language of the menu. used_for: the action that has the key, "" when the key cannot be used at all."""
    if not rec["note"] or language() == "en":
        return rec["note"]
    return tr('%s is also used for "%s", so nothing is set here. Pick another key.') % (rec["wanted"], used_for) if used_for else \
        tr('"%s" cannot be used here. Pick another key.') % rec["wanted"]
