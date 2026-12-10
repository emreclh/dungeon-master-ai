# Çok oyunculu oyun rehberi

Bir kişi (oda sahibi) odayı açar; oyun onun bilgisayarında çalışır, yapay zekâ anlatıcı onun ayarlarını ve API anahtarını kullanır (yapay zekâsız oyun: aşağıda "İnsan GM ile oynamak").
Ötekiler kendi bilgisayarlarına kurdukları oyunla bağlanır. Herkeste oyunun **aynı sürümü** olmalı. Grup en fazla 6 kişi.

## Oda açmak
1. Ana menü → **Çok Oyunculu**. Oyuncu adını yaz, karakterini seç ya da yeni karakter oluştur.
2. Kampanyayı ve istersen hamle süresini seç → **Oda aç**.
3. Windows güvenlik duvarı sorarsa **Özel ağlar** için izin ver. Bir kez sorar.
4. Ekrandaki daveti (`192.168.1.5:8765#AB12CD`) kopyalayıp arkadaşlarına gönder. Herkes "Hazırım" deyince başlat.

## Katılmak
**Çok Oyunculu** → daveti yapıştır → **Odaya bak** → **Seçili karakterimle katıl**.
Kayıtlı karakterinin bir kopyası gider ve seviyesi grubun (oda sahibinin karakterinin) seviyesine eşitlenir. Asıl
karakterin tek kişilik oyununda olduğu gibi kalır.

## Farklı evlerdeyseniz
Davetteki "Aynı ağ / Wi-Fi" adresi yalnızca aynı ağda çalışır. Uzaktan oynamak için ortak bir sanal ağ gerekir:
1. Herkes [Tailscale](https://tailscale.com/download) kurup giriş yapar.
2. Oda sahibi, Tailscale yönetim sayfasından bilgisayarını arkadaşlarıyla paylaşır (Share) ya da onları kendi ağına davet eder.
3. Tailscale açıkken odayı aç; davet listesinde **Tailscale (uzaktan)** satırı çıkar. Onu gönder.

Hamachi kuruluysa onun adresi de **Hamachi (uzaktan)** olarak listelenir. Modemden port açmanı önermeyiz: bağlantı
şifresizdir, oda internete açılmış olur. Tailscale trafiği kendisi şifreler.

## Oyun nasıl işler
- **Keşif:** herkes hamlesini yazar; son kişi de yazınca tur işlenir ve anlatım herkese aynı anda akar. Beklerken hamleni
  geri alabilir ya da değiştirebilirsin.
- **Grubu bağlayan kararlar** (yola çıkmak, dinlenmek, hikâyenin sonu): biri önerir, herkes kabul ederse olur.
- **Savaş:** gerçek inisiyatif; oyuncularla düşmanlar karışık sırayla oynar. Sıran gelince haritada yürü ve eylemini yap.
- **Şifa:** grup panelinden ya da haritadan bir arkadaşına tıkla; şifa büyülerin ve iksirlerin ona gider.
- **Düşen** oyuncu ölüm zarı atar: 3 başarı sabitler, 3 başarısızlık o savaşın dışında bırakır. Kalıcı ölüm yok.
- **Kaçmak** kişiseldir; kaçan o savaşın ödülünden pay almaz.
- **Ganimet:** isteyenler d20 atar, en yüksek alır. Altın ve XP eşit bölünür. 🎁 düğmesiyle eşya ve altın verebilirsin.
- **Oda sahibi** bekleneni atlayabilir (⏭), hamle süresini değiştirebilir, oyuncu çıkarabilir.

## İnsan GM ile oynamak
Oda açarken **Oyunu kim anlatsın?** → **İnsan GM** seçilirse oyunu yapay zekâ değil, aranızdan biri anlatır. API anahtarı ya da
yerel model gerekmez. En az bir GM ve bir oyuncu gerekir.

- **GM oda sahibiyse:** rolünü "GM benim" yap, grubun seviyesini seç, odayı aç. Karakterin olmaz.
- **GM misafirse:** oda sahibi "Oyuncuyum, GM davetle gelecek" der. GM aynı davetle **Odaya bak** → **GM olarak katıl** der.

**GM ekranı.** Solda hikâye akışı ve anlatım kutusu, sağda sekmeler:
- **Masa:** oyuncuların hamleleri ve kodun her biri için önerisi. Öneriyi bırak, zarsız başarılı/başarısız say ya da zarı kendin
  seç → **Hamleleri işle** → anlatımını yaz → **Yayımla**. Yolculuk ve dinlenme önerilerini de burada onaylarsın; kapalı bir yolu
  onaylarsan açılır. Oyunculardan zar isteyebilir, gizli zar atabilirsin.
- **Savaş:** canavar seçerek ya da dengeli karşılaşmayla savaş kur. Sırası gelen düşman için yeşil kareye tıkla (yürür), oyuncuya
  tıkla (saldırır), **Turunu bitir**. "kodda" işaretli düşmanları oyun oynatır. Haritada token taşıyabilir, tuzak kurabilir, zemini
  değiştirebilir, düşman ekleyebilirsin.
- **Hikâye:** konumlar, kilit koşulları, kişilerin sırları, aşamalar, boss ve sonlar. Grubu taşı, yol aç, aşama değiştir, kampanyayı bitir.
- **Grup:** can, mana, altın, XP ve eşya ver ya da al. **Günlük:** özel notların ve yaptığın müdahaleler.

Kurala uymayan bir şey istersen oyun uyarır; **Yine de yap** dersen yapar. Son söz GM'indir.

**Oyuncular neyi görmez?** Düşmanların can sayısını ve zırhını (yalnızca "Yaralı" gibi bir durum), zorluk sınıflarını, sırları,
tuzakları, sonları ve savaş sisi açıkken görüş dışındaki düşmanlarla kareleri. Bunlar ekranda gizlenmez, bilgisayarlarına hiç
gönderilmez.

**GM koparsa** oyun onu bekler. Dönmeyecekse oda sahibi yerini boşaltır, başka biri davetle "GM olarak katıl" der.

**Yapay zekâ taslağı:** oda sahibi GM ise Grup sekmesinden açabilir (varsayılan kapalı). Taslak yalnızca GM'e gelir; düzenleyip
yayımlar. Oda sahibinin anlatıcı ayarlarını kullanır, bulut modelinde ücreti ona yazılır.

## Kopma ve geri dönme
- Bağlantın koparsa oyun kendisi yeniden dener; yerin saklanır. Sen yokken beklenmezsin, savaşta karakterin savunmaya geçer.
- Oyunu kapattıysan **Çok Oyunculu** ekranındaki "… odasına dön" düğmesi kod istemeden yerine alır.
- Oda sahibi odayı kapatınca oyun kaydedilir. "Kayıtlı oyunlara devam et" listesinden yeniden açar; herkes yerine döner.
- Başka bilgisayardan gelen ya da yerini kaybeden oyuncu: oda sahibi önce o yeri boşaltır (oyuncunun yanındaki çıkarma
  düğmesi → "Yerini boşalt"), sonra oyuncu davetle gelip "… olarak devral" düğmesini kullanır.

## Bağlanamıyorsanız
- Oda açık mı ve davet güncel mi? Oda her açıldığında kod değişir.
- Güvenlik duvarı: Windows Güvenliği → Güvenlik duvarı → "Bir uygulamaya izin ver" → **Python** için Özel'i işaretle.
- Wi-Fi "Ortak ağ" olarak ayarlıysa "Özel ağ" yap. Misafir Wi-Fi ağları cihazları birbirinden ayırabilir.
- Uzaktaysanız iki tarafta da Tailscale bağlı mı?

## Güvenlik
Oda açıkken 8765 numaralı port dinlenir, oda kapanınca kapanır. Davet kodu olmadan girilemez. Bağlanan biri yalnızca kendi
karakterini oynatabilir; ayarlarına, API anahtarına, öteki kayıtlarına ve hikâye dosyalarına erişemez. Daveti yalnızca
birlikte oynayacağın kişilere gönder: oyun senin anahtarını kullandığı için anlatım maliyeti de sana yazılır.
