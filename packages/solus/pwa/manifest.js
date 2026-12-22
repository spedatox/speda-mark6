// One app identity, two languages. The page links the manifest of the language in use.
const text = {
  en: {
    description: 'Balances, spending, cards and books in one private place.',
    spend: ['Add spending', 'Spending'], income: ['Add income', 'Income'], transactions: ['Transactions', 'Transactions'],
    csv: 'CSV file', screens: {home: 'Balance and monthly summary', transactions: 'Quick entry and transactions'},
  },
  tr: {
    description: 'Bakiyeler, harcamalar, kartlar ve defterler tek ve özel bir yerde.',
    spend: ['Harcama ekle', 'Harcama'], income: ['Gelir ekle', 'Gelir'], transactions: ['Hesap Hareketleri', 'Hareketler'],
    csv: 'CSV dosyası', screens: {home: 'Bakiye ve aylık özet', transactions: 'Hızlı kayıt ve hesap hareketleri'},
  },
}

export function manifests(asset, exists = () => true) {
  const icon = (name, sizes, purpose) => ({src: asset(`./icons/${name}.png`), sizes, type: 'image/png', purpose})
  const icons = [icon('icon-192', '192x192', 'any'), icon('icon-512', '512x512', 'any'),
    icon('maskable-192', '192x192', 'maskable'), icon('maskable-512', '512x512', 'maskable'), icon('monochrome-512', '512x512', 'monochrome')]
  const build = lang => {
    const words = text[lang]
    const shortcut = ([name, short_name], action) => ({name, short_name, url: `/solus/?action=${action}`, icons: [icons[0]]})
    const screenshots = [['narrow', '780x1688'], ['wide', '1280x800']].flatMap(([form_factor, sizes]) =>
      Object.entries(words.screens).map(([screen, label]) => ({path: `./screenshots/${screen}-${form_factor}-${lang}.jpg`, sizes, form_factor, label})))
      .filter(shot => exists(shot.path)).map(({path, ...shot}) => ({src: asset(path), type: 'image/jpeg', ...shot}))
    return {
      id: '/solus/', name: 'Solus', short_name: 'Solus', description: words.description, lang, dir: 'ltr',
      start_url: '/solus/', scope: '/solus/', display: 'standalone', orientation: 'any',
      background_color: '#0b1f3a', theme_color: '#0b1f3a', categories: ['finance', 'productivity'],
      icons, screenshots,
      shortcuts: [shortcut(words.spend, 'spend'), shortcut(words.income, 'income'), shortcut(words.transactions, 'transactions')],
      launch_handler: {client_mode: 'focus-existing'},
      file_handlers: [{action: '/solus/', name: words.csv, accept: {'text/csv': ['.csv']}, launch_type: 'single-client'}],
      share_target: {action: '/solus/share', method: 'POST', enctype: 'multipart/form-data',
        params: {files: [{name: 'file', accept: ['text/csv', 'text/comma-separated-values', '.csv']}]}},
    }
  }
  return {'manifest.webmanifest': build('en'), 'manifest.tr.webmanifest': build('tr')}
}
