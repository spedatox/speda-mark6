// An invented memory at the size of a real one. Nobody in here exists.
import type { BankId, IaconBoard, IaconOrigin, IaconRecord } from '../src/renderer/src/lib/iacon'

const banks: BankId[] = ['person', 'organization', 'place', 'project', 'course', 'event', 'open', 'fact', 'preference', 'pattern', 'closed', 'original']
const kinds: Partial<Record<BankId, string>> = { event: 'episode', open: 'state', closed: 'state', fact: 'claim', preference: 'preference', pattern: 'pattern', original: 'document' }
const records: IaconRecord[] = []
const add = (bank: BankId, title: string, text: string, more: Partial<IaconRecord> = {}) => {
  const id = (records.length + 1).toString(16).padStart(32, '0')
  records.push({ record_id: id, version: 1, bank, kind: kinds[bank] ?? 'entity', title, text, path: `/memories/${bank}/${id}.json`, content: '', updated_at: '2026-12-20T10:00:00Z',
    editable: true, aliases: [], date: null, until: null, status: null, salience: null, review_on: null, question: null, ends_when: null, countermeasure: null, related: [], ...more })
  return records[records.length - 1]
}
const link = (a: IaconRecord, b: IaconRecord, relation = 'about') => {
  if (a === b || a.related.some(r => r.record_id === b.record_id)) return
  a.related.push({ record_id: b.record_id, relation }); b.related.push({ record_id: a.record_id, relation })
}
const named = (bank: BankId, rows: [string, string][]) => rows.map(([title, text]) => add(bank, title, text))
const people = named('person', [
  ['Deniz Aksoy', 'Üniversiteden yakın arkadaş. Aynı laboratuvarda çalışıyorlar; hafta sonları birlikte yürüyüşe çıkıyorlar.\n\nEkim ayında Eskişehir’e taşındı.'],
  ['Ece Yurt', 'Kardeşi. İzmir’de mimarlık okuyor.'], ['Kerem Tan', 'Tez danışmanı. Toplantıları salı sabahları yapıyor.'], ['Nil Sayar', 'Fotoğraf kulübünün başkanı.'],
  ['Onur Işık', 'Ev arkadaşı.'], ['Selin Kara', 'Staj yaptığı ekibin yöneticisi.'], ['Mira Doğan', ''], ['Baran Uçar', 'Yazılım ekibinden iş arkadaşı.']])
const orgs = named('organization', [['Fotoğraf Kulübü', 'Üniversitenin fotoğraf topluluğu.'], ['Kuzey Yazılım', 'Yaz stajını yaptığı şirket.'], ['Anadolu Laboratuvarı', 'Tez ölçümlerinin yapıldığı laboratuvar.']])
const places = named('place', [['Porsuk kıyısı', 'Yürüyüş yapılan yer.'], ['Kampüs kütüphanesi', 'Sınav haftalarında çalıştığı yer.'], ['Küçük Ev', 'Ailesinin yazlığı.']])
const projects = named('project', [['Hava istasyonu', 'Balkona kurulan, sıcaklık ve nem ölçen küçük istasyon. İlk sürümü çalışıyor; rüzgâr ölçer bekleniyor.'], ['Yıllık', 'Kulübün yıl sonu fotoğraf kitabı.'], ['Tarif defteri', 'Annesinin tariflerinin dijital hâli.'], ['Tez', 'Kent ısı adaları üzerine yüksek lisans tezi.']])
const courses = named('course', [['IST 501 Uygulamalı İstatistik', 'Final projesi 14 Ocak’ta.'], ['CBS 520 Coğrafi Bilgi Sistemleri', 'Haftalık uygulama ödevleri var.']])
projects[0].aliases = ['Balkon istasyonu']
const core = [...people, ...orgs, ...places, ...projects, ...courses]
const did = ['ile ölçüm yaptı', 'için toplantıya katıldı', 'üzerine konuştular', 'için ilk sürümü bitirdi', 'sergisine gitti']
for (let i = 0; i < 170; i++) {
  const a = core[(i * 7) % core.length], b = core[(i * i + 3) % core.length], on = new Date(Date.UTC(2026, 11, 28 - i * 2)).toISOString().slice(0, 10)
  const e = add('event', `${a.title} ${did[i % did.length]}`, 'O gün öğleden sonra buluştular ve işi birlikte bitirdiler.', { date: on })
  link(e, a, 'participant'); if (i % 3) link(e, b)
}
for (let i = 0; i < 24; i++) link(add('open', ['Rüzgâr ölçer siparişi', 'Yıllık için baskı teklifi', 'Tez bölüm 3 düzeltmeleri', 'Ece’nin doğum günü hediyesi'][i % 4] + (i > 3 ? ` ${i}` : ''), 'Sipariş verildi, kargo bekleniyor.', { status: i % 2 ? 'waiting' : 'active', salience: 'normal',
  review_on: `2026-12-${String(8 + i).padStart(2, '0')}`, question: 'Kargo geldi mi?', ends_when: 'Parça eline ulaştığında.',
  content: JSON.stringify({ summary: 'Sipariş verildi, kargo bekleniyor.', status: 'active', salience: 'normal', verified_on: '2026-12-01', review_on: '2026-12-20', question: 'Kargo geldi mi?' }) }), core[(i * 5) % core.length])
for (let i = 0; i < 46; i++) link(add('fact', ['Kahveyi sütsüz içiyor', 'Bisikleti 54 kadro', 'Fotoğraf makinesi bir Fuji X-T4'][i % 3] + (i > 2 ? ` (${i})` : ''), 'Bunu birkaç kez söyledi.'), core[(i * 3) % core.length])
for (const p of ['Toplantıları öğleden sonraya koy', 'Uzun listeler yerine kısa özet ver', 'Saatleri 24 saat biçiminde yaz']) add('preference', p, p)
add('pattern', 'Sınavdan önceki gece geç yatıyor', 'Son üç sınavda da gece ikiden sonra uyudu ve ertesi gün yorgun olduğunu söyledi.', { countermeasure: 'Akşam dokuzda çalışmayı bitirmesini hatırlat.' })
for (let i = 0; i < 90; i++) link(add('closed', `Kapanan konu ${i + 1}`, 'Tamamlandı.', { status: 'completed', date: '2026-11-12' }), core[(i * 11) % core.length])
for (let i = 0; i < 38; i++) link(add('original', `tez/notlar-${i + 1}`, '', { path: `/memories/tez/notlar-${i + 1}.md`, editable: i % 4 > 0, content: '# Ölçüm notları\n\nSıcaklık **iki noktada** alındı.\n\n- Kampüs\n- Porsuk kıyısı' }), core[(i * 2) % core.length])
records.sort((a, b) => a.title.localeCompare(b.title, 'tr'))

export const iaconBoard: IaconBoard = {
  banks: banks.map(id => ({ id, count: records.filter(r => r.bank === id).length })), records,
  chapters: [
    { id: 'c1', title: 'Balkondaki hava istasyonu', summary: 'Yazın başlayan istasyon ekimde veri toplamaya başladı. Deniz kasayı yaptı, Baran yazılımı gözden geçirdi; şimdi eksik olan tek parça rüzgâr ölçer.', updated_at: '2026-12-28T08:00:00Z', record_ids: [projects[0], people[0], people[7]].map(r => r.record_id).concat(projects[0].related.slice(0, 9).map(r => r.record_id)) },
    { id: 'c2', title: 'Tezin ölçüm yazı', summary: 'Kerem Tan ile haziranda plan yapıldı ve ölçümler Anadolu Laboratuvarı’nda tamamlandı.', updated_at: '2026-12-20T08:00:00Z', record_ids: [projects[3], people[2], orgs[2]].map(r => r.record_id).concat(projects[3].related.slice(0, 7).map(r => r.record_id)) },
  ],
}
export const iaconKnown = { enabled: true, available: true, bytes: 900, budget_bytes: 6000, omitted: 0, text: '', items: [
  { handle: 'a', kind: 'core', stable_key: 'x', title: 'Yanıt dili', text: 'Türkçe yazıldığında Türkçe yanıt ver.' },
  { handle: 'b', kind: 'person', stable_key: `iacon:${people[0].record_id}`, title: 'Deniz Aksoy', text: people[0].text.split('\n')[0] }] }
export const iaconOrigin = (id: string): IaconOrigin => {
  const record = records.find(r => r.record_id === id)
  return { said: [{ quote: 'Deniz ekimde Eskişehir’e taşındı, artık hafta sonları görüşüyoruz.', by: 'owner', at: '2026-10-09T18:00:00Z' }],
    history: [{ id: 2, by: 'owner', at: '2026-12-20T10:00:00Z', title: record?.title ?? '', removed: false, text: record?.text ?? '' },
      { id: 1, by: 'orion', at: '2026-10-09T18:00:00Z', title: record?.title ?? '', removed: false, text: 'Üniversiteden arkadaş.' }] }
}
