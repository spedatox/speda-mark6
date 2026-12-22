// Invented books for browser tests and store screenshots. Run only against a disposable server.
export const password = 'Browser fixture password only'
const day = offset => { const d = new Date(); d.setDate(d.getDate() - offset); return d.toLocaleDateString('sv') }

export async function prepare(request, root, language = 'en') {
  const api = root + '/solus/api/v1'
  const send = async (path, data, headers = {}) => {
    const response = await request.post(api + path, {data, headers})
    if (!response.ok()) throw new Error(`${path}: ${response.status()} ${await response.text()}`)
    return response.json()
  }
  if (!(await (await request.get(api + '/auth-status')).json()).configured)
    await send('/setup', {new_password: password}, {'X-API-Key': process.env.SOLUS_TEST_KEY || 'solus-browser-fixture-key'})
  const {csrf} = await send('/login', {password})
  const command = payload => send('/commands', {command_key: crypto.randomUUID(), ...payload}, {'X-Solus-CSRF': csrf})
  const tr = language === 'tr', bookName = tr ? 'Kişisel' : 'Personal'
  const existing = (await (await request.get(api + '/books')).json()).find(b => b.name === bookName)
  if (existing) return {csrf, command, book: existing.id, bookName}
  const {book_id: book} = await command({operation: 'book_create', name: bookName, kind: 'personal', currency: 'TRY', timezone: 'Europe/Istanbul'})
  const account = async (name, account_type) => (await command({operation: 'account_create', book_id: book, name, account_type, currency: 'TRY'})).account_id
  const names = tr ? ['Vadesiz hesap', 'Nakit', 'Birikim', 'Açılış', 'Maaş', 'Market', 'Ulaşım', 'Yeme içme', 'Faturalar']
    : ['Checking', 'Cash', 'Savings', 'Opening', 'Salary', 'Groceries', 'Transport', 'Eating out', 'Utilities']
  const [bank, cash, savings, opening, salary, market, transport, food, bills] = await Promise.resolve().then(async () => {
    const types = ['asset', 'asset', 'asset', 'equity', 'income', 'expense', 'expense', 'expense', 'expense'], ids = []
    for (const [i, name] of names.entries()) ids.push(await account(name, types[i]))
    return ids
  })
  const post = (kind, description, offset, amount, debit, credit) => command({operation: 'post', book_id: book, kind, description, occurred_on: day(offset),
    occurrence_key: crypto.randomUUID(), lines: [{account_id: debit, side: 'debit', amount}, {account_id: credit, side: 'credit', amount}]})
  const w = (en, turkish) => tr ? turkish : en
  await post('opening', w('Opening balance', 'Açılış bakiyesi'), 20, '38400.00', bank, opening)
  await post('opening', w('Opening balance', 'Açılış bakiyesi'), 20, '120000.00', savings, opening)
  await post('income', w('Monthly salary', 'Aylık maaş'), 6, '62500.00', bank, salary)
  await post('transfer', w('Cash withdrawal', 'Nakit çekim'), 5, '3000.00', cash, bank)
  await post('expense', w('Electricity', 'Elektrik'), 4, '1284.60', bills, bank)
  await post('expense', w('Weekly shopping', 'Haftalık alışveriş'), 3, '2415.75', market, bank)
  await post('expense', w('Transit card', 'İstanbulkart'), 2, '600.00', transport, bank)
  await post('expense', w('Dinner with friends', 'Arkadaşlarla yemek'), 1, '1850.00', food, bank)
  await post('expense', w('Bakery', 'Fırın'), 0, '145.50', market, cash)
  return {csrf, command, book, bookName}
}
