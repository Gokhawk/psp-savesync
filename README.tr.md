# PSP SaveSync

[English](README.md)

Gerçek PSP'nin hafıza kartı ile PPSSPP arasında `SAVEDATA` klasörlerini eşitleyen, pencereli ve komut satırlı bir PC aracı. Doğrulanmış bir yedek almadan hiçbir kaydın üzerine yazmaz, hiçbir kaydı silmez.

> **Durum: erken sürüm.** Linux'ta sahte kayıtlarla, bir FAT32 imajında ve gerçek bir hafıza kartında (PSP-3000, ARK CFW) denendi. Pencereli Windows programı gerçek bir Windows 10 bilgisayarda da denendi; PSP kartı ile PPSSPP arasında iki yönde eşitleme yaptı. Önemli kayıtlarının ayrı bir kopyasını sakla.

## Nasıl karar verir

PSP'nin saati çoğu zaman yanlış olduğu için PSP SaveSync tarihleri karşılaştırmaz. Son eşitlemeden sonra her kaydın içeriğini (SHA-256) hatırlar ve o zamandan beri hangi tarafın değiştiğine bakar.

| PSP | PC | Sonuç |
|---|---|---|
| aynı | aynı | bir şey yapılmaz |
| değişti | aynı | PSP → PC |
| aynı | değişti | PC → PSP |
| değişti | değişti, içerik eşit | yalnızca geçmişe yazılır |
| değişti | değişti, içerik farklı | çakışma: sen seçersin |
| geçmiş yok | içerik farklı | çakışma: sen seçersin |
| yeni kayıt | yok | karşı tarafa kopyalanır |
| bir tarafta silinmiş | | sen seçersin: geri kopyala ya da sil |

Bir kayıt klasörü her zaman bir bütündür. İki sürümün dosyaları asla karıştırılmaz.

## Gerekenler

- Python 3.10 ya da üstü (3.14 ile denendi). Başka paket gerekmez. Pencere için ayrıca Tk gerekir (Arch: `tk`, Debian/Ubuntu: `python3-tk`).
- USB modunda PSP ya da kart okuyucuda hafıza kartı.

## Kullanım

Kurmadan, bu klasörün içinden çalıştırabilirsin:

```sh
python -m savesync --help
```

`savesync` ve `savesync-gui` komutlarını kurmak için: `pipx install .`

### Windows programları

`PSP-SaveSync.exe` (pencere) ve `savesync-cli.exe` (komut satırı) için Python gerekmez. Derlemek için Windows'ta şunu çalıştır, dosyalar `dist` klasöründe oluşur:

```sh
python -m pip install pyinstaller
pyinstaller packaging/savesync.spec
```

Programlar imzalı olmadığı için Windows ilk açılışta bilinmeyen yayımcı uyarısı verebilir.

### Pencere

```sh
python -m savesync gui
```

İki klasör çoğu zaman kendiliğinden bulunur, bulunmazsa **Ayarlar**'dan seç. **Karşılaştır**'a bas, bu adım hiçbir şey yazmaz. İşaretli kayıtlar eşitlenir, dokunulmasını istemediğinin işaretini kaldır. Bir kayda tıklayınca iki tarafı, oyunun yazdığı bilgilerle (bölüm, oynama süresi gibi) yan yana görürsün; örneğin çakışmalarda kullanılacak tarafa tıkla. Listenin altındaki düğmeler seçim bekleyen kayıtların hepsini birden belirler. Sonra **Eşitle…** düğmesine basıp özeti onayla. İşaretsiz kayıtlar olduğu gibi kalır. **İşaretlileri yedekle…** düğmesi yalnızca işaretli kayıtları yedekler; bunun için zaten eşit olan kayıtları da işaretleyebilirsin. **Yedekler** sayfasından bir tarafın tamamını yedekleyebilir ve eski sürümleri geri yükleyebilirsin. Sonradan takılan kart kendiliğinden bulunur ama sen bir düğmeye basmadan hiçbir şey karşılaştırılmaz ya da yazılmaz. Pencere ilk açılışta Türkçe ya da İngilizce seçmeni ister. **Ayarlar**'dan dili değiştirebilir, kayıtları sade liste ya da resimli kartlar olarak gösterebilir ve beş renk temasından birini seçebilirsin.

Linux'ta `python -m savesync shortcut` PSP SaveSync'i uygulama menüsüne ekler, `shortcut --remove` kaldırır. Bu klasörü taşırsan komutu yeniden çalıştır.

### Komut satırı

Örneklerde `CARD` hafıza kartının kök dizini, `PPSSPP` ise içinde `PSP/SAVEDATA` bulunan PPSSPP klasörüdür. Linux'ta bu genellikle `~/.config/ppsspp` olur. Windows'ta `Belgeler\PPSSPP` ya da taşınabilir PPSSPP'nin program klasörüdür. Bir yolu yazmazsan PSP SaveSync bulduklarını önerir ama kendiliğinden kullanmaz.

**Eşitlemeden önce PPSSPP'yi kapat ve PSP'de açık oyundan çık.** PPSSPP açıksa PSP SaveSync uyarır.

```sh
# Farkları göster (yalnızca okur)
savesync status --psp CARD --pc PPSSPP

# Önce ne yapılacağını göster, sonra uygula
savesync sync --psp CARD --pc PPSSPP
savesync sync --psp CARD --pc PPSSPP --apply

# Yalnızca bazı kayıtları eşitle
savesync sync --psp CARD --pc PPSSPP ULUS00001DATA00 --apply
```

**`--apply` olmadan hiçbir şey yazılmaz.**

Terminalde `--apply` ile çalıştırınca her çakışma ve silinmiş kayıt için sorar. `--prefer-psp` ya da `--prefer-pc` bütün çakışmaları sormadan çözer. Bunlar silme işlemini asla onaylamaz.

İşin bitince PSP'yi ya da kartı çıkarmadan önce sisteminde "Güvenle kaldır" seçeneğini kullan.

### Yedekler

```sh
savesync backup --psp CARD --apply          # karttaki bütün kayıtları yedekle
savesync backups                            # yedekleri listele
savesync restore BACKUP_ID --psp CARD --apply
```

PC tarafı için `--psp CARD` yerine `--pc PPSSPP` yaz. `restore` önce mevcut kaydı yedekler. Geri yüklenen kayıt, sonraki eşitlemede o tarafta değişmiş sayılır.

Yedekler ve eşitleme geçmişi PC'de durur: Linux'ta `~/.local/share/savesync`, Windows'ta `%LOCALAPPDATA%\savesync`. Yedekler için penceredeki **Ayarlar**'dan başka bir klasör, örneğin başka bir disk seçebilirsin; komut satırı da onu kullanır. Önceki yedekler taşınmaz. Eski yedekler kendiliğinden silinmez:

```sh
savesync verify                             # bütün yedeklerin sağlam olduğunu denetle
savesync prune --keep 5 --apply             # her kaydın son 5 yedeğini tut
```

Aynısını penceredeki **Yedekler** sekmesinden de yapabilirsin.

### Çıkış kodları

| Kod | Anlamı |
|---|---|
| 0 | tamamlandı |
| 1 | tamamlandı ama bazı kayıtlar atlandı, başarısız oldu ya da karar bekliyor |
| 2 | çalıştırılamadı |

## Güvenlik

- Yeni kopya geçici bir adla yazılır, geri okunup doğrulanır, sonra eski kaydın yerine geçer.
- Yazma yarıda kesilirse (örneğin kart çekilirse) eski kayıt kartta ya da yedekte durur. `--apply` ile çalıştırılan sonraki `sync` ya da `restore` klasörü onarır.
- Kartta yalnızca `PSP/SAVEDATA` klasörüne dokunulur.
- Eşitleme geçmişi tek bir karta aittir. Başka bir kartta farklı kayıtlar çakışma sayılır.
- `PARAM.SFO` dosyası eksik ya da bozuk olan, bağ içeren ya da adı FAT'e uymayan kayıtlar raporlanır ve asla eşitlenmez. Yalnızca `PARAM.SFO` dosyası sorunlu olan klasör yine de yedeklenip geri yüklenebilir.
- `ARK_01234` asla eşitlenmez. İçinde kayıt değil, ARK özel yazılımı (CFW) bulunur.

## Uyumluluk

PSP SaveSync dosyaları kopyalar, şifrelerini çözmez ve dönüştürmez. Bir oyunun karşı taraftan gelen kaydı açıp açmayacağı oyuna ve PPSSPP'ye bağlıdır. Oyunun bölgesi ve sürümü de etkileyebilir.

| Oyun | PSP → PPSSPP | PPSSPP → PSP |
|---|---|---|
| GTA: Liberty City Stories (ULUS10041) | çalışıyor | çalışıyor |
| GTA: Vice City Stories (ULUS10160) | çalışıyor | çalışıyor |
| Crisis Core: Final Fantasy VII (ULUS10336) | çalışıyor | çalışıyor |

Bunlar yalnızca şimdiye kadar denenen oyunlar. Çalışsın ya da çalışmasın, başka oyunlarla ilgili bildirimlere açığız: oyunun adını ve kimliğini (ULUS10041 gibi), denediğiniz yönü ve sonucu, ayrıca PSP modelinizi, yazılım sürümünü ve PPSSPP sürümünü yazarak [bir issue açabilirsiniz](https://github.com/Gokhawk/psp-savesync/issues). Lütfen kayıt dosyalarınızı eklemeyin.

PS1 kayıtları (`SLUS…`, `SCUS…` gibi klasörler) da kopyalanır ama PPSSPP PS1 oyunlarını çalıştırmaz.

## Testler

```sh
python -m unittest
```

Testler yalnızca geçici bir klasörde üretilen sahte kayıtları kullanır. Başka bir dosya sisteminde, örneğin bağlı bir FAT32 imajında çalıştırmak için `SAVESYNC_TEST_DIR` değişkenini ayarla.

## Hakkında

Yapay zekâ (Claude) desteğiyle geliştirildi. Sony ya da PPSSPP projesiyle bağlantısı yoktur.

Copyright (C) 2026 Gokhawk. Lisans: [GNU GPL, sürüm 3 veya sonrası](LICENSE). v0.1.0 ve önceki sürümler MIT lisansıyla yayınlandı.
