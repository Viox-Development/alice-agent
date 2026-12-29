"""What the voice says for written Turkish and English text, one example per line."""

from __future__ import annotations

import pytest

from alice.voice.spoken_numbers import normalize
from alice.voice.tone import SentenceSplitter

EXAMPLES = [
    ('Saat 09:05.', 'Saat dokuz sıfır beş.'),
    ('14:05', 'on dört sıfır beş'),
    ('14:00', 'on dört'),
    ('00:15', 'sıfır on beş'),
    ('29.12.2026', 'yirmi dokuz aralık iki bin yirmi altı'),
    ('5.1.2025', 'beş ocak iki bin yirmi beş'),
    ('2026-12-29', 'yirmi dokuz aralık iki bin yirmi altı'),
    ('3 Ocak', 'üç Ocak'),
    ('3,5', 'üç virgül beş'),
    ('3.5', 'üç virgül beş'),
    ('0,05', 'sıfır virgül sıfır beş'),
    ('1.250', 'bin iki yüz elli'),
    ('1.200.000', 'bir milyon iki yüz bin'),
    ('1.234,56', 'bin iki yüz otuz dört virgül elli altı'),
    ('1,234.56', 'bin iki yüz otuz dört virgül elli altı'),
    ('$5', 'beş dolar'),
    ('€3,50', 'üç virgül elli euro'),
    ('₺1.250', 'bin iki yüz elli lira'),
    ('5€', 'beş euro'),
    ('$2 milyon', 'iki milyon dolar'),
    ('5 TL', 'beş TL'),
    ('%40', 'yüzde kırk'),
    ('40%', 'yüzde kırk'),
    ('%12,5', 'yüzde on iki virgül beş'),
    ('120 km/h', 'yüz yirmi kilometre saat'),
    ('10 m/s', 'on metre bölü saniye'),
    ('21°C', 'yirmi bir derece'),
    ('-3 °C', 'eksi üç derece'),
    ('5 mm', 'beş milimetre'),
    ('30 cm', 'otuz santimetre'),
    ('100 m²', 'yüz metrekare'),
    ('8 GB RAM', 'sekiz gigabayt RAM'),
    ('512 MB', 'beş yüz on iki megabayt'),
    ('3 kg', 'üç kilo'),
    ('5-10 dakika', 'beş-on dakika'),
    ('3. kat', 'üçüncü kat'),
    ('15. yüzyıl', 'on beşinci yüzyıl'),
    ("3'te", 'üçte'),
    ("10'dan 5'e", 'ondan beşe'),
    ("1990'lar", 'bin dokuz yüz doksanlar'),
    ('sürüm 0.10.1', 'sürüm sıfır nokta on nokta bir'),
    ('IP 192.168.1.1', 'IP yüz doksan iki nokta yüz altmış sekiz nokta bir nokta bir'),
    ('0532 123 45 67', 'sıfır beş yüz otuz iki yüz yirmi üç kırk beş altmış yedi'),
    ('Kod 007', 'Kod sıfır sıfır yedi'),
    ('Dr. Aksoy', 'Dr. Aksoy'),
    ('vb. şeyler', 'vb. şeyler'),
    ('örn. 5', 'örn. beş'),
    ('Prof. Lee has 3 cats', 'Prof. Lee has üç cats'),
    ('https://example.com/docs', 'https://example.com/docs'),
    ('rapor_v2.pdf', 'rapor_v2.pdf'),
    ('notlar.txt', 'notlar.txt'),
    ('Toplam 5.', 'Toplam beş.'),
    ('Yıl 2026.', 'Yıl iki bin yirmi altı.'),
    ('MP3', 'MP3'),
    ('A4', 'A4'),
    ('5G', 'beş ge'),
    ('3 cats at 5 km', 'üç cats at beş kilometre'),
    ('The total is 42.', 'The total is kırk iki.'),
    ('-5', 'eksi beş'),
    ('3. Cadde', 'üçüncü Cadde'),
    ('2. Sokak No: 5', 'ikinci Sokak No: beş'),
    ('log-2024.txt', 'log-2024.txt'),
    ('dosya (v1.2/notlar-3.md)', 'dosya (v1.2/notlar-3.md)'),
    ('https://example.com/2024/05?id=7 adresi', 'https://example.com/2024/05?id=7 adresi'),
    ('www.example.com/page/3.', 'www.example.com/page/3.'),
    ('12:30:45', 'on iki otuz kırk beş'),
    ('09:05:07', 'dokuz sıfır beş sıfır yedi'),
    ('24:00', 'yirmi dört'),
    ('1/2', 'bir bölü iki'),
    ('7/24 açık', 'yedi yirmi dört açık'),
    ('+90 532', 'artı doksan beş yüz otuz iki'),
]


@pytest.mark.parametrize("written, said", EXAMPLES)
def test_written_text_is_said_as_a_person_would(written, said):
    assert normalize(written) == said


@pytest.mark.parametrize("text", [
    "Dr. Aksoy geldi.", "Elma, armut vb. şeyler aldım.", "Bunu örn. Ankara için dene.",
    "Prof. Dr. Aksoy and Mr. Lee.",
])
def test_an_abbreviation_does_not_end_a_sentence(text):
    s = SentenceSplitter()
    assert s.feed(text + " ") + s.flush() == [text]
