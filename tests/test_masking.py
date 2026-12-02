from app.masking import mask_text


def test_gercek_eposta_gizlenir():
    assert "ali.veli@example.com" not in mask_text("Adresim ali.veli@example.com olsun")


def test_sesli_soylenen_eposta_gizlenir():
    # Whisper "@" işaretini "et" diye yazıyor
    out = mask_text("Evet doğru. Kerem et ornek.com adresini not ettim.")
    assert "ornek.com" not in out and "Kerem" not in out
    assert out.startswith("Evet doğru.")  # eposta dışındaki kısım korunur


def test_isim_ve_rakamli_eposta_gizlenir():
    out = mask_text("Davet Yunus Emre Demirel 579 et gmail.com adresine gidecek.")
    assert "gmail" not in out and "579" not in out and "Demirel" not in out


def test_ismin_tum_gecisleri_gizlenir():
    out = mask_text("Merhaba Utku Bey. Utku yazalım. Teşekkürler Utku Bey.")
    assert "Utku" not in out
    assert "Merhaba" in out and "Teşekkürler" in out


def test_adim_kalibindan_isim_ogrenilir():
    out = mask_text("Adım Ayşe Yılmaz. Ayşe Hanım için kaydı aldım.")
    assert "Ayşe" not in out and "Yılmaz" not in out


def test_telefon_iban_kart_kimlik():
    out = mask_text(
        "Telefon 0532 123 45 67, IBAN TR12 0006 1005 1978 6457 8413 26, "
        "kart 4111 1111 1111 1111, kimlik 12345678901."
    )
    for leak in ("0532", "TR12", "4111", "12345678901"):
        assert leak not in out


def test_kelimeyle_okunan_numara_gizlenir():
    out = mask_text("Numaram sıfır beş yüz otuz iki bir iki üç dört beş altı yedi.")
    assert "otuz" not in out


def test_saat_ve_normal_sayilar_bozulmaz():
    text = "Pazartesi saat on iki bir civarı. Yarın saat 12'de. Bir 10 gün kullandık. 100% olmasa."
    assert mask_text(text) == text


def test_asistan_adi_gizlenmez():
    assert "Defne" in mask_text("Merhaba, ben Defne. Size nasıl yardımcı olabilirim?")

    

def test_isim_sorusundan_sonraki_cevap_gizlenir():
    text = (
        "Ad soyadınızı öğrenebilir miyim? Yunus Emre Demirel. Yunus Emre Demirel. "
        "Demirel Logistik adına kayıt aldım. Başka konu yok."
    )
    out = mask_text(text)
    assert "Yunus" not in out and "Emre" not in out and "Demirel" not in out
    assert "adına kayıt aldım" in out and "Başka konu yok" in out


def test_bozuk_duyulan_isim_cevabi_gizlenir():
    out = mask_text("Adınızı ve soyadınızı alabilir miyim? Utku sormaz. Teşekkürler Utku Bey.")
    assert "Utku" not in out and "sormaz" not in out


def test_isim_cevabindan_once_dolgu_cumle_varsa():
    out = mask_text("Adınızı ve soyadınızı alabilir miyim? Evet, tabii. Ayşe Kara. Teşekkürler.")
    assert "Ayşe" not in out and "Kara" not in out
    assert "Teşekkürler" in out

    

def test_soy_adiniz_ayri_yazilirsa_da_isim_gizlenir():
    out = mask_text("Ad ve soy adınızı öğrenebilir miyim? Yunus Demirel. Demirel Otoservice için cuma saat 6.")
    assert "Yunus" not in out and "Demirel" not in out
    assert "cuma saat 6" in out


def test_noktalamasiz_uzun_isim_cevabi_gizlenir():
    out = mask_text(
        "Adınızı ve soyadınızı alabilir miyim? Yunus Emre Demirel Yunus Emre Demirel Bugün sabah saat 10 gibi oldu."
    )
    assert "Yunus" not in out and "Emre" not in out and "Demirel" not in out
    assert "Bugün sabah saat 10" in out

    

def test_ad_ve_soyad_ayri_sorulursa_isim_gizlenir():
    out = mask_text(
        "Adınızı alabilir miyim? Yunus. Soyadınızı alabilir miyim? Emre Demirel Bugün sabah saat 10 gibi."
    )
    assert "Yunus" not in out and "Emre" not in out and "Demirel" not in out
    assert "Bugün sabah saat 10" in out


def test_sirket_adi_sorusu_isim_sayilmaz():
    out = mask_text("Şirketinizin adını öğrenebilir miyim? Yıldız Emlak. Adresinizi paylaşır mısınız? Merkez Mahallesi.")
    assert "Yıldız Emlak" in out and "Merkez Mahallesi" in out