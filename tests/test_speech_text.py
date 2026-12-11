import pytest
from app.services.speech_text import prepare_for_speech,turkish_cardinal,turkish_ordinal,verbalize_turkish


@pytest.mark.parametrize('n,words',[(0,'sıfır'),(1,'bir'),(10,'on'),(21,'yirmi bir'),(100,'yüz'),(101,'yüz bir'),
    (1000,'bin'),(1001,'bin bir'),(2026,'iki bin yirmi altı'),(66060,'altmış altı bin altmış'),
    (165150,'yüz altmış beş bin yüz elli'),(1000000,'bir milyon'),(2500000000,'iki milyar beş yüz milyon')])
def test_turkish_cardinals_are_separate_words(n,words):
    assert turkish_cardinal(n)==words


@pytest.mark.parametrize('n,words',[(1,'birinci'),(4,'dördüncü'),(7,'yedinci'),(9,'dokuzuncu'),(10,'onuncu'),
    (40,'kırkıncı'),(100,'yüzüncü'),(1000,'bininci'),(21,'yirmi birinci')])
def test_turkish_ordinals_change_only_the_last_word(n,words):
    assert turkish_ordinal(n)==words


@pytest.mark.parametrize('text,spoken',[
    ('Kritik uyarı: 7. günü geçmeden iptal et.','Kritik uyarı: yedinci günü geçmeden iptal et.'),
    ("Kahoot'un 7 günlük denemesi 2026'da da geçerli.","Kahoot'un yedi günlük denemesi iki bin yirmi altıda da geçerli."),
    ('Ceza 66.060 TL.','Ceza altmış altı bin altmış lira.'),
    ('Faiz %3,5 oldu, toplam ₺1.250,75.','Faiz yüzde üç virgül beş oldu, toplam bin iki yüz elli virgül yetmiş beş lira.'),
    ("Toplantı 19.10.2026 saat 14:30'da.",'Toplantı on dokuz Ekim iki bin yirmi altı saat on dört otuzda.'),
    ('Saat 09:05, sürüm v2.5, 3,05 kg.','Saat dokuz sıfır beş, sürüm v iki nokta beş, üç virgül sıfır beş kg.'),
    ("Bu 7.'si. Saat 3. Sonra gel.",'Bu yedincisi. Saat üç. Sonra gel.'),
])
def test_turkish_digits_are_spelled_out(text,spoken):
    assert verbalize_turkish(text)==spoken


def test_language_follows_the_text_not_the_toggle():
    # The production sentence that was read as "seventh günü" under an English toggle.
    assert prepare_for_speech('Kritik uyarı: 7. günü geçmeden iptal etmezsen ücret çekiyorlar.','en-US')==(
        'Kritik uyarı: yedinci günü geçmeden iptal etmezsen ücret çekiyorlar.','tr-TR')
    assert prepare_for_speech('Hope they can work their magic again at 7 tomorrow.','tr-TR')==(
        'Hope they can work their magic again at 7 tomorrow.','en-US')
    # Too short to tell: the requested locale stands.
    assert prepare_for_speech('OK','tr-TR')==('OK','tr-TR')
    assert prepare_for_speech('OK','en-US')==('OK','en-US')


@pytest.mark.parametrize('text,spoken',[
    ('Your call is at 09:00.',"Your call is at nine o'clock."),
    ('Meeting moved to 14:30, then 09:05.','Meeting moved to two thirty PM, then nine oh five.'),
    ('Standup 9:15 am and dinner 7:45 PM.','Standup nine fifteen AM and dinner seven forty-five PM.'),
    ('From 00:00 until 12:00 and 18:00.','From midnight until noon and six PM.'),
])
def test_english_clock_times_are_spoken_naturally(text,spoken):
    assert prepare_for_speech(text,'en-US')==(spoken,'en-US')


def test_turkish_clock_times_are_spoken_naturally():
    assert prepare_for_speech("Toplantın saat 09:00'da, sonra 14:30'da yemek var.",'tr-TR')[0]==(
        'Toplantın saat dokuzda, sonra on dört otuzda yemek var.')
