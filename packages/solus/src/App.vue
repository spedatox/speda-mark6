<script setup>
import BookPosition from './BookPosition.vue'
import solusLogo from './assets/solus-logo.svg'
import { computed, onMounted, reactive, ref, watch, watchEffect } from 'vue'
import { createAPI } from './api'
import { formatAmount, initialLanguage, normalizeAmounts, translate } from './i18n'
import { applyUpdate, checkForUpdate, install, onLaunch, pwa, takeSharedFile } from './pwa'
import { launchAction } from './launch'
const language = ref(initialLanguage())
const t = text => translate(text, language.value)
const fmt = value => formatAmount(value, language.value)
watch(language, value => {
  document.documentElement.lang = value
  try { localStorage.setItem('solus_language', value) } catch {}
  const manifest = document.querySelector('link[rel=manifest]')
  if (manifest) manifest.href = value === 'tr' ? '/solus/manifest.tr.webmanifest' : '/solus/manifest.webmanifest'
}, { immediate: true })
const pendingReads = ref(0)
const loadingData = computed(() => pendingReads.value > 0)
// Whether Solus last answered, and when. The browser's own online flag is only a hint.
const connected = ref(navigator.onLine !== false)
let lastContact = Date.now()
const api = createAPI({onConnection: ok => { connected.value = ok; if (ok) lastContact = Date.now() }})
const localDate = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}` }
const authenticated = ref(false), key = ref(''), busy = ref(false), error = ref(''), notice = ref('')
const password = ref(''), newPassword = ref(''), confirmPassword = ref(''), configured = ref(true)
const setupToken = ref(new URLSearchParams(location.hash.slice(1)).get('setup') || '')
if (setupToken.value) history.replaceState(null,'',location.pathname)
const page = ref('Overview'), books = ref([]), bookId = ref(''), period = ref(localDate().slice(0,7))
const accounts = ref([]), summary = ref(null), entries = ref([]), eventCursor = ref(null), schedules = ref([]), scheduleCursor = ref(null)
const plans = ref([]), forecast = ref(null), legacy = ref([]), statement = ref(null), cardId = ref('')
const book = computed(() => books.value.find(b => b.id === bookId.value))
const cards = computed(() => accounts.value.filter(a => a.account_type === 'liability'))
const configuredCards = computed(() => cards.value.filter(a => a.card_calendar))
const card = computed(() => cards.value.find(a => a.id === cardId.value))
const sameCurrencyAccounts = computed(() => accounts.value.filter(a => !a.closed))
const bookForm = reactive({ name: '', kind: 'personal', currency: 'TRY', timezone: Intl.DateTimeFormat().resolvedOptions().timeZone })
const accountForm = reactive({ name: '', account_type: 'asset', currency: 'TRY' })
const tx = reactive({ kind: 'expense', description: '', occurred_on: localDate(), booked_on: '', billed_on: '', amount: '', debit: '', credit: '', installments: 1, first_due_on: '', first_statement_on: '', document_number: '', party: '', related_event_id: '', allocation: '' })
const advanced = ref(false), lines = ref([{ account_id: '', side: 'debit', amount: '' }, { account_id: '', side: 'credit', amount: '' }])
const calendarForm = reactive({ closing_day: '', rule: 'day', due_day: '', due_offset: '', expected_version: 0, effective_period: '', unbilled_account_id: '' })
const statementForm = reactive({ opens_after: '', closes_on: '', due_on: '', stated_balance: '', minimum_due: '', expected_version: 0 })
const planForm = reactive({ kind: 'budget', frequency: 'monthly', name: '', account_id: '', amount: '', starts_on: localDate(), ends_on: '' })
const reversal = reactive({ id: '', reason: '', occurred_on: localDate() })
const paymentItem = ref(null), paymentBank = ref(''), paymentAmount = ref(''), paymentDate = ref(localDate())
const closeDate = ref(''), csvText = ref(''), csvFileName = ref(''), statementFileName = ref('')
const business = ref(null), reconciliations = ref([])
const recon = reactive({ account_id:'', opens_after:'', closes_on:'', opening_balance:'', closing_balance:'', original:'' })
const planKey=ref(crypto.randomUUID())
const positions=ref({lots:[],valuations:[]})
const investment=reactive({holding_account_id:'',cash_account_id:'',instrument:'',quantity:'',unit_scale:8,cost:'',fee:'0.00',fee_treatment:'capitalize',fee_account_id:'',occurred_on:localDate()})
const sale=reactive({lot_id:'',cash_account_id:'',gain_account_id:'',loss_account_id:'',quantity:'',proceeds:'',fee:'0.00',fee_account_id:'',occurred_on:localDate()})
const valuation=reactive({account_id:'',instrument:'',as_of:localDate(),value:''})

// 'starting' until the first answer; 'offline' when Solus opened without a connection.
const stage = ref('starting'), loadedAt = ref('')
let openedOnce = false
function fail(e) {
  if (e.status === 401) authenticated.value = false
  error.value = !e.unreachable ? e.message
    : api.hasPending() ? 'The connection dropped while saving. Check the earlier save below before entering it again.'
    : navigator.onLine === false ? 'No internet connection.' : 'Solus is not answering right now. Try again shortly.'
}
function clearFigures() {
  authenticated.value = false; sheetOpen.value = false
  accounts.value = []; entries.value = []; summary.value = null; schedules.value = []; plans.value = []; forecast.value = null
  business.value = null; statement.value = null; reconciliations.value = []; positions.value = {lots:[],valuations:[]}; legacy.value = []
  Object.assign(txf, blankFilters()); found.value = null; payees.value = []
}
async function start() {
  try {
    await api.finishLock()
    configured.value = (await api.read('/auth-status')).configured
    await api.resume()
  } catch (e) { stage.value = e.unreachable ? 'offline' : 'ready'; authenticated.value = false; return }
  stage.value = 'ready'; authenticated.value = true
  await act(loadBooks)
}
const retrying = ref(false)
async function retry() {
  if (retrying.value) return
  retrying.value = true
  try { if (stage.value === 'offline') await start(); else await api.read('/auth-status') } catch {} finally { retrying.value = false }
}
async function act(fn) {
  if (busy.value) return
  busy.value = true; error.value = ''; notice.value = ''
  try { await fn() } catch (e) { fail(e) }
  finally { busy.value = false }
}
async function login() { await act(async () => { await api.login(password.value); password.value=''; authenticated.value = true; await loadBooks() }) }
async function setup() { await act(async()=>{if(newPassword.value!==confirmPassword.value) throw new Error('Passwords do not match.');await api.setup(key.value,newPassword.value,setupToken.value);key.value='';setupToken.value='';password.value=newPassword.value;newPassword.value='';confirmPassword.value='';configured.value=true;await api.login(password.value);password.value='';authenticated.value=true;await loadBooks()}) }
async function changePassword() { await act(async()=>{if(newPassword.value!==confirmPassword.value) throw new Error('Passwords do not match.');await api.changePassword(password.value,newPassword.value);password.value='';newPassword.value='';confirmPassword.value='';authenticated.value=false;notice.value='Password changed. All sessions were revoked; sign in again.'}) }
async function logout() { await act(async () => { try { await api.logout() } catch (e) { if (!e.unreachable) throw e; api.lockLater(); stage.value = 'offline' } clearFigures() }) }
async function loadBooks() {
  books.value = await api.read('/books')
  if (!bookId.value && books.value.length) bookId.value = (books.value.find(b=>b.revision>0) || books.value[0]).id
  if (bookId.value) await loadBook()
  openedOnce = true
  await openLaunch()
}
// Each screen loads only the reports it shows; the rest load when it is opened.
const pageNeeds = {
  'Overview':['forecast','business'], 'Accounts':['business'], 'Settings':['business'], 'Plans':['plans','forecast'],
  'Reports':['business','reconciliations'], 'Journal':['schedules'], 'Obligations':['schedules'],
  'Cards & statements':['schedules','statement'], 'Investments':['positions'],
}
let loadedReports = new Set()
const reportLoaders = {
  forecast: async prefix => { forecast.value = await api.read(prefix+`/forecast?period=${period.value}`) },
  business: async prefix => { business.value = await api.read(prefix+`/business?period=${period.value}`) },
  plans: async prefix => { plans.value = await api.read(prefix+'/plans') },
  reconciliations: async prefix => { reconciliations.value = await api.read(prefix+'/reconciliations') },
  positions: async prefix => { positions.value = await api.read(prefix+`/positions?period=${period.value}`) },
  schedules: async prefix => { const o = await api.read(prefix+'/schedules'); schedules.value = o.items; scheduleCursor.value = o.next_cursor },
  statement: async () => { if (card.value?.card_calendar) await loadStatement(); else statement.value = null },
}
async function loadPageData() {
  if (!bookId.value) return
  const prefix = `/books/${bookId.value}`
  const needed = (pageNeeds[page.value] || []).filter(name => !loadedReports.has(name))
  if (!needed.length) return
  needed.forEach(name => loadedReports.add(name))
  pendingReads.value++
  try { await Promise.all(needed.map(name => reportLoaders[name](prefix))) }
  catch (e) { needed.forEach(name => loadedReports.delete(name)); throw e }
  finally { pendingReads.value-- }
}
async function loadBook() {
  pendingReads.value++
  try {
  if (!bookId.value) return
  const prefix = `/books/${bookId.value}`
  const [p,a,s,e] = await Promise.all([
    api.read(prefix+'/payees'),
    api.read(prefix+'/accounts'), api.read(prefix+`/summary?period=${period.value}`), api.read(prefix+'/events'),
  ])
  loadedAt.value = new Intl.DateTimeFormat(language.value === 'tr' ? 'tr-TR' : 'en-GB', {hour:'2-digit', minute:'2-digit'}).format(new Date())
  payees.value = p; accounts.value = a; summary.value = s; entries.value = e.items; eventCursor.value = e.next_cursor
  loadedReports = new Set()
  if (!cards.value.some(c => c.id === cardId.value)) cardId.value = configuredCards.value[0]?.id || cards.value[0]?.id || ''
  fillCalendar()
  await loadPageData()
  } finally { pendingReads.value-- }
}

async function save(payload, message = 'Saved. The journal and receipt committed together.') {
  const receipt = await api.write(normalizeAmounts(payload, language.value))
  notice.value = message
  await loadBooks()
  return receipt
}
async function createBook() { await act(async () => { const r = await save({ operation:'book_create', ...bookForm }); bookId.value=r.book_id; bookForm.name=''; await loadBook() }) }
async function createAccount() { await act(async () => { await save({ operation:'account_create', book_id:bookId.value, ...accountForm }); accountForm.name='' }) }
async function post() {
  await act(async () => {
    const postingLines = advanced.value ? lines.value : [{account_id:tx.debit,side:'debit',amount:tx.amount},{account_id:tx.credit,side:'credit',amount:tx.amount}]
    const payload = { operation:'post', book_id:bookId.value, kind:tx.kind, description:tx.description, occurred_on:tx.occurred_on, lines:postingLines }
    if (tx.booked_on) payload.booked_on=tx.booked_on
    if (tx.billed_on) payload.billed_on=tx.billed_on
    if (tx.kind==='card_purchase') { payload.installments=tx.installments; if (tx.first_statement_on) payload.first_statement_on=tx.first_statement_on }
    if (['invoice','bill','loan_disbursement'].includes(tx.kind) && tx.first_due_on) {
      payload.first_due_on=tx.first_due_on; payload.schedule_amount=tx.amount; payload.schedule_currency=accounts.value.find(a=>a.id===tx.debit)?.currency
      payload.installments=tx.installments
    }
    if (tx.related_event_id) payload.related_event_id=tx.related_event_id
    if (tx.allocation) payload.settlements=[{item_id:tx.allocation,amount:tx.amount}]
    if (tx.document_number || tx.party) payload.document={number:tx.document_number || null,party:tx.party || null}
    await save(payload); tx.description=''; tx.amount='';tx.related_event_id='';tx.allocation=''
  })
}
function fillCalendar() {
  const c=card.value?.card_calendar
  Object.assign(calendarForm,{closing_day:c?.closing_day || '',rule:c?.due_offset ? 'offset':'day',due_day:c?.due_day || '',due_offset:c?.due_offset || '',expected_version:c?.version || 0,effective_period:c ? period.value : '',unbilled_account_id:c?.history?.at(-1)?.unbilled_account_id || ''})
}
async function saveCalendar() { await act(async()=>{await save({operation:'card_calendar_put',book_id:bookId.value,account_id:cardId.value,unbilled_account_id:calendarForm.unbilled_account_id || null,closing_day:calendarForm.closing_day,due_day:calendarForm.rule==='day'?calendarForm.due_day:null,due_offset:calendarForm.rule==='offset'?calendarForm.due_offset:null,expected_version:calendarForm.expected_version,effective_period:calendarForm.effective_period || null},'Card dates saved. Existing installment dates remain in their history.')}) }
async function loadStatement() {
  pendingReads.value++
  try {
  if (!card.value?.card_calendar) { statement.value=null; return }
  statement.value=await api.read(`/books/${bookId.value}/statement?account_id=${cardId.value}&period=${period.value}`)
  Object.assign(statementForm,{opens_after:statement.value.opens_after,closes_on:statement.value.closes_on,due_on:statement.value.due_on,stated_balance:statement.value.stated_balance ?? '',minimum_due:statement.value.minimum_due ?? '',expected_version:statement.value.statement_version || 0})
  } finally { pendingReads.value-- }
}
async function saveStatement() { await act(async()=>{ await save({operation:'card_statement_put',book_id:bookId.value,account_id:cardId.value,period:period.value,...statementForm,stated_balance:statementForm.stated_balance || null,minimum_due:statementForm.minimum_due || null},'Statement dates and supplied bank figures saved.'); await loadStatement() }) }
async function reverse() { await act(async()=>{await save({operation:'reverse',book_id:bookId.value,event_id:reversal.id,reason:reversal.reason,occurred_on:reversal.occurred_on}); reversal.id=''; reversal.reason=''}) }
function selectPayment(item) { paymentItem.value=item; paymentAmount.value=item.remaining; page.value='Obligations' }
async function pay() { await act(async()=>{
  const item=paymentItem.value
  const original=await api.read(`/books/${bookId.value}/events?event_id=${item.event_id}`)
  const event=original.items.find(e=>e.id===item.event_id)
  if(!event) throw new Error('Original event unavailable; refresh the obligations list.')
  const principal=event.lines.filter(l=>['asset','liability'].includes(l.account_type))
  if(principal.length!==1) throw new Error('Use the advanced journal for this multi-account obligation.')
  const receiving=principal[0]
  const invoice=event.kind==='invoice'
  await save({operation:'post',book_id:bookId.value,kind:invoice?'invoice_payment':event.kind==='bill'?'bill_payment':'debt_payment',description:`Payment: ${item.description}`,occurred_on:paymentDate.value,
    lines:[{account_id:receiving.account_id,side:invoice?'credit':'debit',amount:paymentAmount.value},{account_id:paymentBank.value,side:invoice?'debit':'credit',amount:paymentAmount.value}],settlements:[{item_id:item.id,amount:paymentAmount.value}]})
  paymentItem.value=null
}) }
async function moreEvents() { await act(async()=>{const r=await api.read(`/books/${bookId.value}/events?before=${eventCursor.value}`); entries.value.push(...r.items); eventCursor.value=r.next_cursor}) }
async function moreSchedules() { await act(async()=>{const r=await api.read(`/books/${bookId.value}/schedules?after=${scheduleCursor.value}`); schedules.value.push(...r.items); scheduleCursor.value=r.next_cursor}) }
async function addPlan() { await act(async()=>{const a=accounts.value.find(a=>a.id===planForm.account_id); await save({operation:'plan_put',book_id:bookId.value,plan_key:planKey.value,expected_version:0,...planForm,currency:a.currency,ends_on:planForm.ends_on || null}); planKey.value=crypto.randomUUID();planForm.name=''; planForm.amount=''}) }
async function recoverReceipt() { await act(async()=>{const r=await api.recover();notice.value=r.status==='cancelled'?'Earlier save was cancelled before posting.':`Earlier command saved. Receipt ${r.command_key}. Review its posted result before recording another occurrence.`;await loadBooks()}) }
async function resolveReceipt() { await act(async()=>{const r=await api.resolve();notice.value=r.status==='cancelled'?'Earlier save was cancelled before posting. You can submit a new action.':'Earlier save already committed. Review its recorded result before submitting another occurrence.';await loadBooks()}) }
async function buyInvestment() { await act(async()=>{await save({operation:'investment_buy',book_id:bookId.value,...investment,fee_account_id:investment.fee_account_id || null});investment.quantity='';investment.cost=''}) }
async function sellInvestment() { await act(async()=>{await save({operation:'investment_sell',book_id:bookId.value,...sale,fee_account_id:sale.fee_account_id || null});sale.quantity='';sale.proceeds=''}) }
async function saveValuation() { await act(async()=>{await save({operation:'valuation_put',book_id:bookId.value,...valuation},'Dated valuation saved. Unrealized movement remains separate from posted income.')}) }
async function togglePlan(p) { await act(async()=>{await save({operation:'plan_put',book_id:bookId.value,plan_key:p.plan_key,expected_version:p.version,kind:p.kind,name:p.name,account_id:p.account_id,amount:p.amount,currency:p.currency,starts_on:p.starts_on,ends_on:p.ends_on,frequency:p.frequency,active:!p.active})}) }
async function closePeriod(reopen=false) { await act(async()=>{await save({operation:'close_period',book_id:bookId.value,through:reopen?null:closeDate.value,expected_revision:book.value.revision},reopen?'Periods reopened; the command remains in audit history.':'Period closed against new postings and corrections.')}) }
async function loadLegacy() { await act(async()=>{legacy.value=(await api.read('/legacy')).items}) }
async function importCsv() { await act(async()=>{
  const check=()=>api.read(`/books/${bookId.value}/import-preview`,{method:'POST',body:JSON.stringify({csv:csvText.value})})
  let checked=await check(), created=0
  if(checked.missing_categories){
    // New categories named in the file are added to the book, then the file is imported.
    for(const c of checked.missing_categories){ await api.write({operation:'account_create',book_id:bookId.value,name:c.name,account_type:c.account_type,currency:currency.value}); created++ }
    checked=await check()
    if(checked.missing_categories) throw new Error('Some categories could not be created.')
  }
  await save({operation:'import_commit',book_id:bookId.value,original:csvText.value,source_hash:checked.source_hash},'Import committed atomically; the original and row identities are retained.')
  if(created) notice.value=`${t('Import committed atomically; the original and row identities are retained.')} ${t('New categories added:')} ${created}`
  csvText.value='';csvFileName.value=''
}) }
function autoMatch(view) {
  // Each statement row takes one unused ledger movement of the same amount,
  // preferring one booked on the row's date; the server re-verifies everything.
  const used=new Set()
  return view.rows.map(row=>{
    const open=row.candidates.filter(c=>!used.has(c.event_id))
    const pick=open.find(c=>c.dates.includes(row.date)) || open[0]
    if(!pick) throw new Error('A statement row has no matching ledger entry. Record the missing transaction first.')
    used.add(pick.event_id)
    return {row_ref:row.row_ref,event_id:pick.event_id}
  })
}
async function reconcile() { await act(async()=>{const statementInput=normalizeAmounts(recon, language.value);const view=await api.read(`/books/${bookId.value}/reconciliation-preview`,{method:'POST',body:JSON.stringify(statementInput)});await save({operation:'reconcile',book_id:bookId.value,...recon,expected_revision:view.revision,source_hash:view.source_hash,matches:autoMatch(view)},'Statement reconciled: source rows, balances and ledger movements all match.');recon.original='';statementFileName.value=''}) }
async function readCsvFile(event) {
  const file=event.target.files?.[0]; event.target.value=''
  return file ? await readCsv(file) : null
}
async function readCsv(file) {
  if(file.size>1_000_000) { error.value='CSV must be text under 1 MB.'; return null }
  const bytes=await file.arrayBuffer()
  // Spreadsheet exports are UTF-8 or, from Turkish Excel, Windows-1254.
  let text
  try { text=new TextDecoder('utf-8',{fatal:true}).decode(bytes) } catch { text=new TextDecoder('windows-1254').decode(bytes) }
  return {name:file.name,text}
}
async function chooseImportFile(event) { const f=await readCsvFile(event); if(f){csvText.value=f.text;csvFileName.value=f.name} }
async function chooseStatementFile(event) { const f=await readCsvFile(event); if(f){recon.original=f.text;statementFileName.value=f.name} }
function downloadCsv(name, rows) {
  // Turkish Excel lists with semicolons; a BOM keeps Turkish letters intact.
  const sep=language.value==='tr'?';':','
  const cell=v=>{const s=String(v ?? '');return /[";,\n\r\t]/.test(s)?`"${s.replaceAll('"','""')}"`:s}
  const blob=new Blob(['\ufeff'+rows.map(r=>r.map(cell).join(sep)).join('\r\n')+'\r\n'],{type:'text/csv;charset=utf-8'})
  const url=URL.createObjectURL(blob), a=document.createElement('a');a.href=url;a.download=name;a.click();URL.revokeObjectURL(url)
}
function templateDate(offset=0) { const d=new Date();d.setDate(d.getDate()-offset);const iso=`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;return language.value==='tr'?iso.split('-').reverse().join('.'):iso }
function templateAmount(value) { return language.value==='tr'?value.replace('.',','):value }
function downloadImportTemplate() {
  const tr=language.value==='tr'
  const named=(types,fallback,skip)=>accounts.value.find(a=>types.includes(a.account_type) && !a.closed && a.report_role!=='review' && a.id!==skip?.id && (types[0]!=='liability' || a.card_calendar))?.name || fallback
  const bankAccount=accounts.value.find(a=>a.account_type==='asset' && !a.closed && a.report_role!=='review')
  const bank=bankAccount?.name || (tr?'Banka':'Bank'), card=named(['liability'],tr?'Kredi Kartı':'Credit card')
  const spend=named(['expense'],tr?'Market':'Groceries'), earn=named(['income'],tr?'Maaş':'Salary')
  downloadCsv(tr?'solus-ice-aktarma-sablonu.csv':'solus-import-template.csv',[
    ['date','description','amount','account','category','installments'],
    [templateDate(3),tr?'Market alışverişi':'Grocery shopping',templateAmount('-1250.50'),bank,spend,''],
    [templateDate(2),tr?'Telefon (3 taksit)':'Phone (3 installments)',templateAmount('-9000.00'),card,spend,'3'],
    [templateDate(1),tr?'Aylık maaş':'Monthly salary',templateAmount('45000.00'),bank,earn,''],
    [templateDate(0),tr?'Kart borcu ödemesi':'Card payment',templateAmount('-5000.00'),bank,card,''],
  ])
}
function downloadStatementTemplate() {
  const tr=language.value==='tr'
  downloadCsv(tr?'solus-ekstre-sablonu.csv':'solus-statement-template.csv',[
    ['date','description','amount','event_ref'],
    [templateDate(1),tr?'Market alışverişi':'Grocery shopping',templateAmount('-1250.50'),'statement-001'],
    [templateDate(0),tr?'Gelen havale':'Incoming transfer',templateAmount('3000.00'),'statement-002'],
  ])
}
// ---- Personal-finance view over the ledger: money in, money out, between accounts.
const mainNav = ['Overview', 'Transactions', 'Accounts', 'Plans', 'Import & history']
const tabNav = mainNav.slice(0, 4), sheetNav = mainNav.slice(4)
const sheetOpen = ref(false)
const advancedNav = ['Journal', 'Cards & statements', 'Obligations', 'Investments', 'Reports', 'Period controls']
// Company bookkeeping stays out of a personal book unless the owner asks for it.
const bookkeepingNav = ['Journal', 'Reports', 'Period controls']
const showBookkeeping = ref(false)
try { showBookkeeping.value = localStorage.getItem('solus_bookkeeping') === '1' } catch {}
function setBookkeeping(value) { showBookkeeping.value = value; try { if (value) localStorage.setItem('solus_bookkeeping', '1'); else localStorage.removeItem('solus_bookkeeping') } catch {} }
const moreNav = computed(() => showBookkeeping.value || (book.value && book.value.kind !== 'personal') ? advancedNav : advancedNav.filter(item => !bookkeepingNav.includes(item)))
const showAdvanced = ref(advancedNav.includes(page.value))
function go(target) { if (target !== page.value) history.pushState({page:target}, ''); show(target) }
function show(target) { page.value = target; sheetOpen.value = false; notice.value = ''; error.value = ''; if (advancedNav.includes(target)) showAdvanced.value = true; window.scrollTo?.({top:0}); if (authenticated.value) loadPageData().catch(fail) }
const scaleOf = text => (String(text).split('.')[1] || '').length
function toMinor(text, scale) {
  const [whole, fraction=''] = String(text).replace('-','').split('.')
  const value = BigInt(whole + fraction.padEnd(scale,'0').slice(0,scale))
  return String(text).startsWith('-') ? -value : value
}
function addMoney(values) {
  const scale = Math.max(0, ...values.map(scaleOf))
  const total = values.reduce((sum, v) => sum + toMinor(v, scale), 0n)
  const sign = total < 0n ? '-' : '', digits = (total < 0n ? -total : total).toString().padStart(scale + 1, '0')
  return scale ? `${sign}${digits.slice(0,-scale)}.${digits.slice(-scale)}` : sign + digits
}
const negate = v => String(v).startsWith('-') ? String(v).slice(1) : (/^0(\.0+)?$/.test(String(v)) ? String(v) : '-' + v)
const currency = computed(() => book.value?.currency || 'TRY')
const moneyAccounts = computed(() => (summary.value?.balances || [])
  .filter(b => ['asset','liability'].includes(b.type) && b.report_role !== 'review')
  .map(b => ({...b, account: accounts.value.find(a => a.id === b.account_id)}))
  .filter(b => !b.account?.closed))
const netWorth = computed(() => {
  const own = moneyAccounts.value.filter(b => b.currency === currency.value)
  if (!own.length) return null
  return addMoney(own.map(b => b.type === 'asset' ? b.amount : negate(b.amount)))
})
const monthTotals = computed(() => summary.value?.totals?.[currency.value] || {income:'0.00', expense:'0.00', net_income:'0.00'})
const spending = computed(() => (summary.value?.categories || []).filter(c => c.type === 'expense' && c.currency === currency.value && !c.amount.startsWith('-')))
const earning = computed(() => (summary.value?.categories || []).filter(c => c.type === 'income' && c.currency === currency.value && !c.amount.startsWith('-')))
const share = (part, list) => { const total = list.reduce((s, c) => s + Number(c.amount), 0); return total ? Math.max(2, Math.round(Number(part) / total * 100)) : 0 }
const categories = computed(() => accounts.value.filter(a => ['expense','income'].includes(a.account_type) && !a.closed))
const ownAccounts = computed(() => accounts.value.filter(a => ['asset','liability'].includes(a.account_type) && !a.closed && a.report_role !== 'review'))
const palette = ['#2563eb','#0d9488','#f59e0b','#db2777','#7c3aed','#ea580c','#059669','#0891b2','#dc2626','#4f46e5']
function tint(name='') { let h = 0; for (const ch of name) h = (h * 31 + ch.codePointAt(0)) >>> 0; return palette[h % palette.length] }
const initials = name => (name || '?').trim().split(/\s+/).slice(0,2).map(w => w[0]).join('').toLocaleUpperCase(language.value)
// What one recorded event means to its owner: spent, received or moved.
function simple(e) {
  const lines = e.lines || []
  const own = lines.filter(l => ['asset','liability'].includes(l.account_type))
  const spend = lines.find(l => l.account_type === 'expense'), earn = lines.find(l => l.account_type === 'income')
  const from = own.find(l => l.side === 'credit'), to = own.find(l => l.side === 'debit')
  if (spend) {
    const out = spend.side === 'debit'
    return {direction: out ? 'out' : 'in', amount: spend.amount, currency: spend.currency, category: spend.account, account: (out ? from : to)?.account || ''}
  }
  if (earn) return {direction: earn.side === 'credit' ? 'in' : 'out', amount: earn.amount, currency: earn.currency, category: earn.account, account: to?.account || from?.account || ''}
  if (lines.some(l => l.account_type === 'equity')) {
    const line = own[0] || lines[0]
    const positive = (line.side === 'debit') === (line.account_type === 'asset')
    return {direction: positive ? 'in' : 'out', amount: line.amount, currency: line.currency, category: 'Opening balance', account: line.account}
  }
  return {direction: 'transfer', amount: (to || lines[0])?.amount, currency: (to || lines[0])?.currency, category: to?.account || '', account: from?.account || ''}
}
// Searching and filtering read the whole ledger on the server, not the loaded page.
const blankFilters = () => ({q:'', direction:'all', payee:'', category:'', account:'', since:'', until:'', min_amount:'', max_amount:'', sort:'newest', group_by:''})
const txf = reactive(blankFilters()), showFilters = ref(false), payees = ref([])
const found = ref(null), searching = ref(false), nameDraft = ref('')
const txExtra = computed(() => ['payee','category','account','since','until','min_amount','max_amount','group_by'].filter(k => String(txf[k]).trim()).length + (txf.sort !== 'newest'))
const txActive = computed(() => !!(txf.q.trim() || txf.direction !== 'all' || txExtra.value))
function txQuery() {
  const query = new URLSearchParams()
  for (const [name, value] of Object.entries(txf)) {
    const text = String(value).trim()
    if (text && !(name === 'direction' && text === 'all')) query.set(name, text)
  }
  return query
}
let searchRun = 0, searchTimer
async function runSearch(cursor = '') {
  const run = ++searchRun
  if (!txActive.value || !bookId.value) { found.value = null; searching.value = false; return }
  const query = txQuery()
  if (cursor) query.set('cursor', cursor)
  searching.value = true
  try {
    const result = await api.read(`/books/${bookId.value}/search?${query}`)
    // A slower answer to an earlier question must not replace the current one.
    if (run !== searchRun) return
    found.value = cursor ? {...result, items: [...found.value.items, ...result.items], possible: found.value.possible, groups: found.value.groups} : result
    error.value = ''
  } catch (e) {
    if (run !== searchRun) return
    found.value = null; error.value = e.message
    if (e.status === 401) authenticated.value = false
  } finally { if (run === searchRun) searching.value = false }
}
watch(txf, () => {
  clearTimeout(searchTimer); searchRun++
  found.value = null; nameDraft.value = ''; searching.value = txActive.value
  searchTimer = setTimeout(runSearch, 250)
})
watch(entries, () => { if (txActive.value) runSearch() })
async function loadPayees() { payees.value = await api.read(`/books/${bookId.value}/payees`) }
// A payee is a label over the ledger: saving one re-reads the results, not the book.
async function savePayee(changes, message) {
  await act(async () => {
    const receipt = await api.write({operation:'payee_put', book_id:bookId.value, ...(found.value?.payee ? {payee_id:found.value.payee.id} : {}), ...changes})
    notice.value = message; nameDraft.value = ''
    await loadPayees()
    if (changes.active === false) txf.payee = ''
    else if (!found.value?.payee) { txf.q = ''; txf.payee = receipt.payee.id; return }
    await runSearch()
  })
}
async function exportFound(format) {
  await act(async () => {
    const query = txQuery(); query.set('format', format); query.set('language', language.value)
    const url = URL.createObjectURL(await api.download(`/books/${bookId.value}/export?${query}`)), a = document.createElement('a')
    a.href = url; a.download = `solus-${localDate()}.${format}`; a.click(); URL.revokeObjectURL(url)
  })
}
const nonzero = v => !/^0(\.0+)?$/.test(v)
const groupLabel = g => /^\d{4}-\d{2}$/.test(g.key) ? new Intl.DateTimeFormat(language.value === 'tr' ? 'tr-TR' : 'en-GB', {month:'long', year:'numeric'}).format(new Date(g.key + '-01T12:00:00')) : t(g.label)
const viewed = list => list.map(e => ({...e, view: simple(e)}))
const visibleEntries = computed(() => txActive.value ? viewed(found.value?.items || [])
  : viewed(entries.value).sort((a, b) => b.occurred_on.localeCompare(a.occurred_on)))
const visibleGroups = computed(() => [
  ...(['largest','smallest'].includes(txf.sort) ? (visibleEntries.value.length ? [{date:'', items:visibleEntries.value}] : []) : groupByDay(visibleEntries.value)),
  ...(txActive.value ? groupByDay(viewed(found.value?.possible || [])).map((g, i) => ({...g, possible: true, first: !i})) : []),
])
function groupByDay(list) {
  const groups = []
  for (const e of list) {
    const last = groups.at(-1)
    if (last?.date === e.occurred_on) last.items.push(e); else groups.push({date: e.occurred_on, items: [e]})
  }
  return groups
}
function dayLabel(iso) {
  const today = localDate(), d = new Date(iso + 'T12:00:00'), y = new Date(); y.setDate(y.getDate() - 1)
  const yesterday = `${y.getFullYear()}-${String(y.getMonth()+1).padStart(2,'0')}-${String(y.getDate()).padStart(2,'0')}`
  if (iso === today) return t('Today')
  if (iso === yesterday) return t('Yesterday')
  return new Intl.DateTimeFormat(language.value === 'tr' ? 'tr-TR' : 'en-GB', {day:'numeric', month:'long', weekday:'long', year: iso.slice(0,4) === today.slice(0,4) ? undefined : 'numeric'}).format(d)
}
const monthLabel = computed(() => new Intl.DateTimeFormat(language.value === 'tr' ? 'tr-TR' : 'en-GB', {month:'long', year:'numeric'}).format(new Date(period.value + '-01T12:00:00')))
const signed = v => v.direction === 'out' ? '−' : v.direction === 'in' ? '+' : ''
const expanded = ref('')
// Quick entry: the owner says what happened; the ledger sides follow from the accounts.
const quick = reactive({mode:'out', amount:'', description:'', date: localDate(), account:'', category:'', to:'', installments:1})
const quickAccount = computed(() => accounts.value.find(a => a.id === quick.account))
const quickIsCard = computed(() => quick.mode === 'out' && quickAccount.value?.account_type === 'liability')
watch(() => quick.mode, () => { quick.category = ''; quick.to = '' })
async function submitQuick() {
  await act(async () => {
    const from = quickAccount.value
    if (!from) throw new Error('Choose an account.')
    let kind, debit, credit
    if (quick.mode === 'out') {
      debit = quick.category; credit = from.id
      if (from.account_type === 'liability') {
        if (!from.card_calendar) throw new Error('Set this card\'s statement dates first (Advanced → Cards & statements).')
        kind = 'card_purchase'
      } else kind = 'expense'
    } else if (quick.mode === 'in') {
      debit = from.id; credit = quick.category; kind = 'income'
    } else {
      const to = accounts.value.find(a => a.id === quick.to)
      if (!to || to.id === from.id) throw new Error('Choose two different accounts.')
      debit = to.id; credit = from.id
      kind = {'asset/asset':'transfer','liability/asset':'debt_payment','asset/liability':'loan_disbursement'}[`${to.account_type}/${from.account_type}`] || 'journal'
    }
    const payload = {operation:'post', book_id:bookId.value, kind, description:quick.description, occurred_on:quick.date,
      lines:[{account_id:debit, side:'debit', amount:quick.amount}, {account_id:credit, side:'credit', amount:quick.amount}]}
    if (kind === 'card_purchase') payload.installments = quick.installments
    await save(payload, 'Saved.')
    quick.amount = ''; quick.description = ''; quick.installments = 1
  })
}
const accountKinds = [
  {value:'bank', type:'asset', label:'Bank account'}, {value:'cash', type:'asset', label:'Cash / wallet'},
  {value:'card', type:'liability', label:'Credit card'}, {value:'loan', type:'liability', label:'Loan / debt'},
  {value:'expense', type:'expense', label:'Spending category'}, {value:'income', type:'income', label:'Income category'},
  {value:'equity', type:'equity', label:'Opening balance (technical)'},
]
const newAccount = reactive({kind:'bank', name:''})
async function addAccount() {
  const kind = accountKinds.find(k => k.value === newAccount.kind)
  await act(async () => { const r = await save({operation:'account_create', book_id:bookId.value, name:newAccount.name, account_type:kind.type, currency:currency.value}, 'Saved.'); newAccount.name = ''
    if (newAccount.kind === 'card' && r?.account_id) { cardId.value = r.account_id; go('Cards & statements') } })
}
function balanceOf(id) { return moneyAccounts.value.find(b => b.account_id === id) }
function exportJournal() {
  const blob=new Blob([JSON.stringify({book:book.value,scope:'Loaded journal page(s)',events:entries.value},null,2)],{type:'application/json'})
  const url=URL.createObjectURL(blob), a=document.createElement('a');a.href=url;a.download='solus-journal.json';a.click();URL.revokeObjectURL(url)
}
watch(bookId,()=>{ Object.assign(txf, blankFilters()); tx.debit='';tx.credit='';cardId.value='';act(loadBook) })
watch(period,()=>act(loadBook))
watch(cardId,()=>{fillCalendar();loadedReports.delete('statement');if((pageNeeds[page.value]||[]).includes('statement'))act(loadStatement)})
// ---- Installed app: what Solus was opened with, idle lock, connection and updates.
let launch = null, launchFile = null
async function openLaunch() {
  if (!launch || !bookId.value) return
  const {page: target, mode} = launch, file = launchFile
  const missing = launch.shared && !file
  launch = null; launchFile = null
  go(target)
  if (mode) quick.mode = mode
  if (missing) error.value = 'The shared file could not be read. Choose it here instead.'
  if (file) {
    const csv = await readCsv(file)
    if (csv) { csvText.value = csv.text; csvFileName.value = csv.name; notice.value = 'File ready. Check the book, then import it.' }
  }
}
async function receiveLaunch(url, file) {
  const next = file ? launchAction('/solus/?action=import') : launchAction(url)
  if (!next) return
  launchFile = file || (next.shared ? await takeSharedFile() : null)
  launch = next
  if (authenticated.value && !busy.value) await openLaunch()
}
const idleLimit = 30 * 60 * 1000
async function checkIdle() {
  // The server ends an idle session at the same limit; this also takes the figures off the screen.
  if (!authenticated.value || busy.value || Date.now() - lastContact < idleLimit) return
  clearFigures(); stage.value = 'starting'
  await start()
}
const typing = computed(() => !!(password.value || newPassword.value || key.value || setupToken.value))
// Before anything was opened there is nothing to lose, so a new version applies by itself.
watchEffect(() => { if (pwa.updateReady && stage.value !== 'starting' && !authenticated.value && !openedOnce && !typing.value && !busy.value && !launch) applyUpdate() })
watchEffect(() => { document.title = authenticated.value ? `${t(page.value)} · Solus` : 'Solus' })
const updateCheck = ref('')
async function lookForUpdate() {
  updateCheck.value = 'Checking…'
  updateCheck.value = {failed:'Could not check. Try again when you are connected.', found:'Downloading the new version…', latest:'You have the latest version.'}[await checkForUpdate()]
}
const installHidden = ref(false)
try { installHidden.value = localStorage.getItem('solus_install_hidden') === '1' } catch {}
const offerInstall = computed(() => !pwa.installed && !installHidden.value && (pwa.canInstall || pwa.apple))
function hideInstall() { installHidden.value = true; try { localStorage.setItem('solus_install_hidden', '1') } catch {} }
onMounted(async () => {
  history.replaceState({page:page.value}, '')
  const opened = location.href
  if (location.search) history.replaceState({page:page.value}, '', location.pathname)
  addEventListener('popstate', event => show(event.state?.page || 'Overview'))
  addEventListener('offline', () => { connected.value = false })
  addEventListener('online', retry)
  addEventListener('keydown', event => { if (event.key === 'Escape') sheetOpen.value = false })
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { checkIdle(); if (!connected.value) retry() } })
  setInterval(() => { if (document.visibilityState === 'visible') { checkIdle(); if (!connected.value) retry() } }, 20_000)
  onLaunch(receiveLaunch)
  await receiveLaunch(opened, null)
  await start()
})
</script>

<template>
  <div v-if="pwa.updateReady && (authenticated || openedOnce || typing)" class="update-toast" role="status"><span>{{ t("A new version of Solus is ready.") }}</span><button class="small" @click="applyUpdate" :disabled="busy">{{ t("Update") }}</button></div>
  <div v-if="stage!=='ready'" class="login-shell" :aria-busy="stage==='starting'">
    <img class="brandmark" :src="solusLogo" alt="Solus logo" width="128" height="128">
    <span v-if="stage==='starting'" class="loading-spinner on-dark" role="status" :aria-label="t('Loading data…')"></span>
    <section v-else class="login-card offline-card"><h2>{{ t("Solus can't connect") }}</h2><p>{{ t("Your books stay on your server and are never stored on this device, so Solus needs a connection to open them.") }}</p><button @click="retry" :disabled="retrying">{{ t(retrying ? 'Connecting…' : 'Try again') }}</button><small>{{ t("Solus opens by itself when the connection returns.") }}</small></section>
  </div>
  <div v-else-if="!authenticated" class="login-shell"><label class="language-picker">{{ t('Language') }}<select v-model="language" :aria-label="t('Language')"><option value="tr">Türkçe</option><option value="en">English</option></select></label>
    <img class="brandmark" :src="solusLogo" alt="Solus logo" width="128" height="128"><span class="eyebrow">{{ t("YOUR BOOKS, PRECISELY") }}</span><h1>{{ t("Solus") }}</h1>
    <p>{{ t("A clear view of your money.") }}<br>{{ t("Personal finances and business books, in one place.") }}</p>
    <form v-if="configured" class="login-card" @submit.prevent="login"><h2>{{ t("Welcome back") }}</h2><label>{{ t("Password") }}<input :disabled="busy" v-model="password" type="password" autocomplete="current-password" maxlength="256" required></label><button :disabled="busy">{{ t(busy?'Signing in…':'Open your books →') }}</button><small>{{ t("Private financial workspace. Sessions lock after 30 minutes of inactivity.") }}</small></form>
    <form v-else class="login-card" @submit.prevent="setup"><h2>{{ t("Set your Solus password") }}</h2><p v-if="setupToken">{{ t("Your private setup link is ready. Choose a password to protect your books.") }}</p><label v-else>{{ t("Owner API key (first setup only)") }}<input :disabled="busy" v-model="key" type="password" autocomplete="off" required></label><label>{{ t("New password") }}<input :disabled="busy" v-model="newPassword" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label><label>{{ t("Confirm password") }}<input :disabled="busy" v-model="confirmPassword" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label><button :disabled="busy">{{ t("Set password & open Solus →") }}</button><small>{{ t("Use a unique password or passphrase with at least 12 characters. You can change it in Settings.") }}</small></form>
    <p v-if="error" role="alert" class="error">{{ t(error) }}</p>
    <p v-if="notice" role="status" class="notice">{{ t(notice) }}</p>
  </div>
  <div v-else class="shell">
    <aside>
      <a class="brand" href="/solus/"><img class="brand-logo" :src="solusLogo" alt="" width="40" height="40"><span>{{ t("Solus") }}<small>{{ t("Personal finance") }}</small></span></a>
      <nav :aria-label="t('Main navigation')">
        <button v-for="item in tabNav" :key="item" :class="{selected:page===item}" :aria-current="page===item ? 'page' : undefined" @click="go(item)"><span class="nav-icon" :data-icon="item" aria-hidden="true"></span>{{ t(item) }}</button>
        <button class="more-tab" :class="{selected:!tabNav.includes(page)}" :aria-expanded="sheetOpen" @click="sheetOpen=!sheetOpen"><span class="nav-icon" data-icon="Advanced" aria-hidden="true"></span>{{ t("More") }}</button>
        <div class="nav-rest" :class="{open:sheetOpen}">
          <button v-for="item in sheetNav" :key="item" :class="{selected:page===item}" @click="go(item)"><span class="nav-icon" :data-icon="item" aria-hidden="true"></span>{{ t(item) }}</button>
          <button class="nav-group" :aria-expanded="showAdvanced" @click="showAdvanced=!showAdvanced"><span class="nav-icon" data-icon="Advanced" aria-hidden="true"></span>{{ t("Advanced") }}<span class="chevron" aria-hidden="true">{{ showAdvanced ? '▾' : '▸' }}</span></button>
          <template v-if="showAdvanced || sheetOpen"><button v-for="item in moreNav" :key="item" class="sub" :class="{selected:page===item}" @click="go(item)">{{ t(item) }}</button></template>
          <button :class="{selected:page==='Settings'}" @click="go('Settings')"><span class="nav-icon" data-icon="Settings" aria-hidden="true"></span>{{ t("Settings") }}</button>
          <button class="sheet-lock" @click="logout" :disabled="busy"><span class="nav-icon" data-icon="Lock" aria-hidden="true"></span>{{ t("Lock workspace") }}</button>
        </div>
      </nav>
      <div class="aside-bottom"><span class="dot" :class="{off:!connected}"></span> {{ t(connected ? "Connected to Igor" : "No connection") }}<button class="quiet" @click="logout" :disabled="busy">{{ t("Lock workspace") }}</button></div>
    </aside>
    <div v-if="sheetOpen" class="sheet-scrim" @click="sheetOpen=false"></div>
    <main :aria-busy="busy || loadingData"><header class="topbar"><div><span class="eyebrow">{{ book?.name || t('PERSONAL FINANCES') }}</span><h1>{{ t(page) }}</h1></div><div class="toolbar"><label class="language-picker">{{ t('Language') }}<select v-model="language" :aria-label="t('Language')"><option value="tr">Türkçe</option><option value="en">English</option></select></label><label v-if="books.length>1">{{ t("Book") }}<select :disabled="busy" :aria-label="t('Book')" v-model="bookId"><option value="" disabled>{{ t("Select a book") }}</option><option v-for="b in books" :value="b.id" :key="b.id">{{b.name}}</option></select></label><label>{{ t("Reporting month") }}<input :disabled="busy" v-model="period" type="month" required></label><button class="icon-button" @click="act(loadBook)" :disabled="busy" :aria-label="t('Refresh')" :title="t('Refresh')">↻</button></div></header>
      <div v-if="!connected" class="offline-bar" role="status"><span><strong>{{ t("No connection") }}</strong> {{ t("Nothing new can be saved for now.") }}<template v-if="loadedAt">{{ " " + t("Figures loaded at") }} {{loadedAt}}.</template></span><button class="secondary small" @click="retry" :disabled="retrying">{{ t(retrying ? 'Connecting…' : 'Try again') }}</button></div>
      <p v-if="error" class="error" role="alert">{{ t(error) }}</p><p v-if="notice" class="notice" role="status">{{ t(notice) }}</p><div v-if="api.hasPending()"><button class="secondary" @click="recoverReceipt" :disabled="busy">{{ t("Check earlier command receipt") }}</button> <button class="secondary" @click="resolveReceipt" :disabled="busy">{{ t("Resolve earlier save") }}</button><p>{{ t("Resolve returns the saved result if it committed, or cancels the unfinished save so it cannot arrive later. Recorded transactions remain intact.") }}</p></div><div v-if="busy" class="loading-overlay" role="status" aria-live="polite" aria-atomic="true"><div class="loading-card"><span class="loading-spinner" aria-hidden="true"></span><strong>{{ t(loadingData ? 'Loading data…' : 'Working…') }}</strong><span v-if="loadingData">{{book?.name}} · {{period}}</span><small>{{ t('Please wait; the screen will update when this finishes.') }}</small></div></div>
      <section v-if="!books.length" class="panel"><h2>{{ t(books.length?'Add a book':'Start with a book') }}</h2><p>{{ t("Keep personal and business activity in separate books. You name the books and accounts.") }}</p><form @submit.prevent="createBook" class="form-grid"><label>{{ t("Name") }}<input :disabled="busy" v-model="bookForm.name" required maxlength="120" :placeholder="t('Name your book')"></label><label>{{ t("Purpose") }}<select :disabled="busy" :aria-label="t('Purpose')" v-model="bookForm.kind"><option value="personal">{{ t("Personal") }}</option><option value="business">{{ t("Freelance / business") }}</option></select></label><label>{{ t("Currency") }}<input :disabled="busy" v-model="bookForm.currency" required maxlength="3"></label><label>{{ t("Timezone") }}<input :disabled="busy" v-model="bookForm.timezone" required></label><button :disabled="busy">{{ t("Create book") }}</button></form></section>
      <section v-if="page==='Settings'" class="panel"><h2>{{ t("Solus app") }}</h2>
        <p v-if="pwa.installed">{{ t("Solus is installed on this device.") }}</p>
        <template v-else-if="pwa.canInstall"><p>{{ t("Install Solus to open it from your home screen or taskbar, in its own window.") }}</p><button @click="install">{{ t("Install Solus") }}</button></template>
        <p v-else-if="pwa.apple">{{ t("To install, tap Share, then Add to Home Screen. On a Mac, choose Add to Dock in Safari's File menu.") }}</p>
        <p v-else>{{ t("To install, choose Install or Add to Home Screen in your browser menu. Chrome, Edge and Safari support this.") }}</p>
        <div v-if="pwa.supported" class="app-update"><button class="secondary small" @click="lookForUpdate" :disabled="updateCheck==='Checking…'">{{ t("Check for updates") }}</button><small role="status">{{ pwa.updateReady ? '' : t(updateCheck) }}</small></div>
      </section>
      <section v-if="page==='Settings'" class="panel"><h2>{{ t("Bookkeeping tools") }}</h2><p>{{ t("Accounting entries, reports and closing months. You do not need these to follow your own money.") }}</p><button type="button" class="secondary" :aria-pressed="showBookkeeping" @click="setBookkeeping(!showBookkeeping)">{{ t(showBookkeeping ? 'Hide bookkeeping tools' : 'Show bookkeeping tools') }}</button></section>
      <section v-if="page==='Settings'" class="panel"><h2>{{ t("Password & security") }}</h2><button class="secondary" @click="logout" :disabled="busy">{{ t("Lock workspace") }}</button><p>{{ t("Changing your password signs out every Solus browser session. Your accounting records remain intact.") }}</p><form @submit.prevent="changePassword" class="form-grid"><label>{{ t("Current password") }}<input :disabled="busy" v-model="password" type="password" autocomplete="current-password" required maxlength="256"></label><label>{{ t("New password") }}<input :disabled="busy" v-model="newPassword" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label><label>{{ t("Confirm new password") }}<input :disabled="busy" v-model="confirmPassword" type="password" autocomplete="new-password" minlength="12" maxlength="256" required></label><button :disabled="busy">{{ t("Change password & sign out") }}</button></form><p>{{ t("Login attempts are limited. Sessions expire after 30 minutes of inactivity or 8 hours, and authorize only the Solus API. Passwords are stored as salted, memory-hard hashes.") }}</p></section>
      <template v-if="book">
        <div v-if="page==='Overview'" class="home">
          <section v-if="offerInstall" class="install-card"><img :src="solusLogo" alt="" width="36" height="36"><div><strong>{{ t("Keep Solus one tap away") }}</strong><span>{{ t(pwa.canInstall ? "Install Solus to open it from your home screen or taskbar, in its own window." : "To install, tap Share, then Add to Home Screen. On a Mac, choose Add to Dock in Safari's File menu.") }}</span></div><div class="install-actions"><button v-if="pwa.canInstall" class="small" @click="install">{{ t("Install") }}</button><button class="quiet" @click="hideInstall">{{ t("Not now") }}</button></div></section>
          <section class="hero">
            <div class="hero-main">
              <span class="hero-label">{{ t("Total balance") }} · {{currency}}</span>
              <strong class="hero-amount">{{ netWorth===null ? '—' : fmt(netWorth) }} <small>{{currency}}</small></strong>
              <span class="hero-note" v-if="business?.review_accounts?.length">{{ t("Some account history is missing, so this total may not be your real balance yet.") }}</span>
              <span class="hero-note" v-else>{{ t("Bank and cash minus card and loan debt.") }}</span>
            </div>
            <div class="hero-month">
              <span class="hero-label">{{ monthLabel }}</span>
              <div class="flow"><span class="flow-icon in" aria-hidden="true">↓</span><span>{{ t("Money in") }}<strong>+{{ fmt(monthTotals.income) }}</strong></span></div>
              <div class="flow"><span class="flow-icon out" aria-hidden="true">↑</span><span>{{ t("Money out") }}<strong>−{{ fmt(monthTotals.expense) }}</strong></span></div>
              <div class="flow net"><span>{{ t("Left over") }}</span><strong :class="{negative:monthTotals.net_income.startsWith('-')}">{{ fmt(monthTotals.net_income) }}</strong></div>
            </div>
            <div class="hero-actions"><button @click="quick.mode='out';go('Transactions')">＋ {{ t("Add spending") }}</button><button class="ghost" @click="quick.mode='in';go('Transactions')">{{ t("Add income") }}</button><button class="ghost" @click="go('Import & history')">{{ t("Import file") }}</button></div>
          </section>
          <div v-if="!accounts.length" class="panel empty"><h2>{{ t("Your money starts here.") }}</h2><p>{{ t("Add your bank accounts, cards and spending categories, then record transactions or import a file.") }}</p><button @click="go('Accounts')">{{ t("Set up accounts →") }}</button></div>
          <section v-if="moneyAccounts.length" class="account-strip" :aria-label="t('Your accounts')">
            <article v-for="b in moneyAccounts" :key="b.account_id" class="account-card" :class="b.type==='liability' ? 'debt' : 'asset'" @click="go('Accounts')">
              <span class="account-name">{{b.name}}</span>
              <small>{{ t(b.type==='liability' ? (b.account?.card_calendar ? 'Credit card' : 'Loan / debt') : 'Bank or cash') }}</small>
              <strong>{{ fmt(b.amount) }} <small>{{b.currency}}</small></strong>
              <small v-if="b.type==='liability'">{{ t("Current debt") }}<template v-if="b.account?.card_calendar"> · {{ t("Statement day") }} {{b.account.card_calendar.closing_day}}</template></small>
              <small v-else>{{ t("Available") }}</small>
            </article>
          </section>
          <div class="home-grid">
            <section class="panel">
              <div class="panel-heading"><h2>{{ t("Where your money went") }}</h2><span class="muted">{{ monthLabel }}</span></div>
              <div v-for="c in spending" :key="c.account_id" class="category-row">
                <span class="avatar" :style="{background:tint(c.name)}">{{ initials(c.name) }}</span>
                <div class="category-main"><div class="category-top"><span>{{c.name}}</span><strong>{{ fmt(c.amount) }} {{c.currency}}</strong></div><div class="bar"><span :style="{width:share(c.amount,spending)+'%',background:tint(c.name)}"></span></div></div>
              </div>
              <p v-if="!spending.length" class="muted">{{ t("No spending recorded this month.") }}</p>
              <template v-if="earning.length"><h3>{{ t("Income") }}</h3><div v-for="c in earning" :key="c.account_id" class="tx-row compact"><span class="avatar" :style="{background:tint(c.name)}">{{ initials(c.name) }}</span><span class="tx-main">{{c.name}}</span><strong class="positive">+{{ fmt(c.amount) }} {{c.currency}}</strong></div></template>
            </section>
            <section class="panel">
              <div class="panel-heading"><h2>{{ t("Recent transactions") }}</h2><button class="quiet" @click="go('Transactions')">{{ t("See all →") }}</button></div>
              <div v-for="g in groupByDay(visibleEntries.slice(0,8))" :key="g.date" class="day-group">
                <span class="day-label">{{ dayLabel(g.date) }}</span>
                <div v-for="e in g.items" :key="e.id" class="tx-row"><span class="avatar" :style="{background:e.view.direction==='transfer'?'#64748b':tint(e.view.category)}">{{ e.view.direction==='transfer' ? '⇄' : initials(e.view.category) }}</span><span class="tx-main">{{e.description}}<small>{{ t(e.view.category) }}<template v-if="e.view.account"> · {{e.view.account}}</template></small></span><strong :class="e.view.direction">{{ signed(e.view) }}{{ fmt(e.view.amount) }} <small>{{e.view.currency}}</small></strong></div>
              </div>
              <p v-if="!entries.length" class="muted">{{ t("No transactions yet.") }}</p>
            </section>
            <section class="panel" v-if="forecast?.items?.length">
              <div class="panel-heading"><h2>{{ t("Coming up") }}</h2><button class="quiet" @click="go('Obligations')">{{ t("Installments →") }}</button></div>
              <div v-for="(item,index) in forecast.items.slice(0,6)" :key="index" class="tx-row compact"><span class="avatar soft" aria-hidden="true">◷</span><span class="tx-main">{{item.name}}<small>{{ t(item.source) }} · {{item.date || period}}</small></span><strong>{{ fmt(item.amount) }} <small>{{item.currency}}</small></strong></div>
            </section>
          </div>
        </div>
        <div v-if="page==='Accounts'">
          <section class="account-grid">
            <article v-for="a in ownAccounts" :key="a.id" class="account-card" :class="a.account_type==='liability' ? 'debt' : 'asset'">
              <span class="account-name">{{a.name}}</span>
              <small>{{ t(a.account_type==='liability' ? (a.card_calendar ? 'Credit card' : 'Loan / debt') : 'Bank or cash') }} · {{a.currency}}</small>
              <strong>{{ balanceOf(a.id) ? fmt(balanceOf(a.id).amount) : '—' }}</strong>
              <button v-if="a.account_type==='liability'" class="card-link" @click="cardId=a.id;go('Cards & statements')">{{ t(a.card_calendar?'Edit card dates':'Set up card dates') }} →</button>
            </article>
          </section>
          <div class="home-grid">
            <section class="panel">
              <h2>{{ t("Add an account or category") }}</h2>
              <form @submit.prevent="addAccount">
                <div class="kind-picker"><button v-for="k in accountKinds.filter(k=>k.value!=='equity')" :key="k.value" type="button" class="chip" :class="{active:newAccount.kind===k.value}" @click="newAccount.kind=k.value">{{ t(k.label) }}</button></div>
                <div class="form-grid"><label>{{ t("Name") }}<input :disabled="busy" v-model="newAccount.name" required maxlength="120" :placeholder="t(newAccount.kind==='expense'?'e.g. Groceries':newAccount.kind==='income'?'e.g. Salary':newAccount.kind==='card'?'e.g. Bonus card':'e.g. Main account')"></label><button :disabled="busy">{{ t("Add") }}</button></div>
                <button type="button" class="quiet" @click="newAccount.kind='equity'">{{ t("Need opening balances? Add an opening balance account") }}</button>
                <p v-if="newAccount.kind==='equity'" class="muted">{{ t("Import rows with this account as the category to set where each account started.") }}</p>
              </form>
            </section>
            <section class="panel">
              <h2>{{ t("Categories") }}</h2>
              <h3>{{ t("Spending") }}</h3>
              <div class="tag-cloud"><span v-for="c in categories.filter(c=>c.account_type==='expense')" :key="c.id" class="tag"><i :style="{background:tint(c.name)}"></i>{{c.name}}</span></div>
              <h3>{{ t("Income") }}</h3>
              <div class="tag-cloud"><span v-for="c in categories.filter(c=>c.account_type==='income')" :key="c.id" class="tag"><i :style="{background:tint(c.name)}"></i>{{c.name}}</span></div>
              <p v-if="!categories.length" class="muted">{{ t("No categories yet.") }}</p>
            </section>
          </div>
          <details class="panel"><summary>{{ t("Books") }}</summary>
            <p>{{ t("Keep personal and business activity in separate books. You name the books and accounts.") }}</p>
            <form @submit.prevent="createBook" class="form-grid"><label>{{ t("Name") }}<input :disabled="busy" v-model="bookForm.name" required maxlength="120" :placeholder="t('Name your book')"></label><label>{{ t("Purpose") }}<select :disabled="busy" :aria-label="t('Purpose')" v-model="bookForm.kind"><option value="personal">{{ t("Personal") }}</option><option value="business">{{ t("Freelance / business") }}</option></select></label><label>{{ t("Currency") }}<input :disabled="busy" v-model="bookForm.currency" required maxlength="3"></label><label>{{ t("Timezone") }}<input :disabled="busy" v-model="bookForm.timezone" required></label><button :disabled="busy">{{ t("Create book") }}</button></form>
          </details>
        </div>
        <div v-if="page==='Transactions'" class="tx-page">
          <section class="panel quick">
            <div class="segmented" role="tablist" :aria-label="t('Transaction type')">
              <button v-for="m in [['out','Spending'],['in','Earning'],['transfer','Transfer']]" :key="m[0]" role="tab" :aria-selected="quick.mode===m[0]" :class="{active:quick.mode===m[0]}" type="button" @click="quick.mode=m[0]">{{ t(m[1]) }}</button>
            </div>
            <form @submit.prevent="submitQuick">
              <label class="amount-field">{{ t("Amount") }}<span><input :disabled="busy" v-model="quick.amount" inputmode="decimal" required :placeholder="language==='tr' ? '0,00' : '0.00'" :aria-label="t('Amount')"><em>{{currency}}</em></span></label>
              <div class="form-grid">
                <label>{{ t("Description") }}<input :disabled="busy" v-model="quick.description" required maxlength="500" :placeholder="t(quick.mode==='out'?'e.g. Groceries at Migros':quick.mode==='in'?'e.g. December salary':'e.g. Card payment')"></label>
                <label>{{ t(quick.mode==='transfer' ? 'From' : quick.mode==='in' ? 'Into account' : 'Paid with') }}<select :disabled="busy" v-model="quick.account" required :aria-label="t('Account')"><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in ownAccounts.filter(a=>quick.mode!=='in' || a.account_type==='asset')" :key="a.id" :value="a.id">{{a.name}}</option></select></label>
                <label v-if="quick.mode!=='transfer'">{{ t("Category") }}<select :disabled="busy" v-model="quick.category" required :aria-label="t('Category')"><option value="" disabled>{{ t("Select category") }}</option><option v-for="c in categories.filter(c=>c.account_type===(quick.mode==='out'?'expense':'income'))" :key="c.id" :value="c.id">{{c.name}}</option></select></label>
                <label v-else>{{ t("To") }}<select :disabled="busy" v-model="quick.to" required :aria-label="t('To')"><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in ownAccounts.filter(a=>a.id!==quick.account)" :key="a.id" :value="a.id">{{a.name}}</option></select></label>
                <label>{{ t("Date") }}<input :disabled="busy" v-model="quick.date" type="date" :max="localDate()" required></label>
                <label v-if="quickIsCard">{{ t("Installments") }}<input :disabled="busy" v-model.number="quick.installments" type="number" min="1" max="600" required></label>
              </div>
              <div class="quick-actions"><button :disabled="busy">{{ t("Save") }}</button><button v-if="!categories.length" type="button" class="quiet" @click="go('Accounts')">{{ t("Add categories first →") }}</button></div>
            </form>
          </section>
          <section class="panel">
            <div class="list-tools"><input v-model="txf.q" type="search" maxlength="120" :placeholder="t('Search transactions')" :aria-label="t('Search transactions')"><div class="chips"><button v-for="f in [['all','All'],['out','Money out'],['in','Money in'],['transfer','Transfers']]" :key="f[0]" type="button" class="chip" :class="{active:txf.direction===f[0]}" @click="txf.direction=f[0]">{{ t(f[1]) }}</button></div><button type="button" class="secondary small" :aria-expanded="showFilters" @click="showFilters=!showFilters">{{ t("Filters") }}<template v-if="txExtra"> ({{txExtra}})</template></button><button v-if="txActive" type="button" class="quiet" @click="Object.assign(txf, blankFilters())">{{ t("Clear") }}</button></div>
            <div v-if="showFilters" class="form-grid tx-filters">
              <label>{{ t("Payee") }}<select v-model="txf.payee"><option value="">{{ t("Any") }}</option><option v-for="p in payees" :key="p.id" :value="p.id">{{p.name}}</option></select></label>
              <label>{{ t("In category") }}<select v-model="txf.category"><option value="">{{ t("Any") }}</option><option v-for="a in accounts.filter(a=>['expense','income'].includes(a.account_type))" :key="a.id" :value="a.id">{{a.name}}</option></select></label>
              <label>{{ t("In account") }}<select v-model="txf.account"><option value="">{{ t("Any") }}</option><option v-for="a in accounts.filter(a=>['asset','liability'].includes(a.account_type))" :key="a.id" :value="a.id">{{a.name}}</option></select></label>
              <label>{{ t("From date") }}<input v-model="txf.since" type="date" :max="txf.until || undefined"></label>
              <label>{{ t("To date") }}<input v-model="txf.until" type="date" :min="txf.since || undefined"></label>
              <label>{{ t("Smallest amount") }}<input v-model="txf.min_amount" inputmode="decimal"></label>
              <label>{{ t("Largest amount") }}<input v-model="txf.max_amount" inputmode="decimal"></label>
              <label>{{ t("Sort by") }}<select v-model="txf.sort"><option value="newest">{{ t("Newest first") }}</option><option value="oldest">{{ t("Oldest first") }}</option><option value="largest">{{ t("Largest first") }}</option><option value="smallest">{{ t("Smallest first") }}</option></select></label>
              <label>{{ t("Subtotals by") }}<select v-model="txf.group_by"><option value="">{{ t("None") }}</option><option value="month">{{ t("Month") }}</option><option value="year">{{ t("Year") }}</option><option value="payee">{{ t("Payee") }}</option><option value="category">{{ t("Category") }}</option><option value="account">{{ t("Account") }}</option></select></label>
            </div>
            <template v-if="txActive && found">
              <div class="tx-found"><p class="muted" role="status">{{ found.count }} {{ t("found in") }} {{ found.searched.transactions }} {{ t("transactions") }}<template v-for="(sums,code) in found.totals" :key="code"><span v-if="nonzero(sums.in)"> · {{ t("Money in") }} {{ fmt(sums.in) }} {{code}}</span><span v-if="nonzero(sums.out)"> · {{ t("Money out") }} {{ fmt(sums.out) }} {{code}}</span><span v-if="nonzero(sums.transfer)"> · {{ t("Transfers") }} {{ fmt(sums.transfer) }} {{code}}</span></template></p>
                <span v-if="found.count" class="chips"><button type="button" class="secondary small" :disabled="busy" @click="exportFound('xlsx')">Excel</button><button type="button" class="secondary small" :disabled="busy" @click="exportFound('csv')">CSV</button></span></div>
              <div v-if="found.payee" class="payee-card"><strong>{{found.payee.name}}</strong><small>{{ t("Counts these names on every past and future transaction:") }}</small>
                <div class="chips"><span v-for="n in found.payee.names" :key="n" class="tag">{{n}}<button v-if="found.payee.names.length>1" type="button" class="quiet" :aria-label="t('Remove name')+' '+n" :disabled="busy" @click="savePayee({remove_names:[n]}, 'Name removed.')">×</button></span></div>
                <form class="list-tools" @submit.prevent="savePayee({add_names:[nameDraft]}, 'Name saved.')"><input v-model="nameDraft" required maxlength="120" :placeholder="t('Another name or IBAN')" :aria-label="t('Another name or IBAN')"><button class="secondary small" :disabled="busy">{{ t("Add name") }}</button><button type="button" class="quiet" :disabled="busy" @click="savePayee({active:false}, 'Payee removed. Its transactions are unchanged.')">{{ t("Remove payee") }}</button></form></div>
              <button v-else-if="txf.q.trim().length>2" type="button" class="quiet" :disabled="busy" @click="savePayee({name:txf.q.trim()}, 'Payee saved.')">＋ {{ t("Save as payee:") }} {{txf.q.trim()}}</button>
              <div v-if="found.groups?.length" class="table-scroll"><table class="tx-groups"><thead><tr><th>{{ t("Subtotals") }}</th><th>{{ t("Count") }}</th><th>{{ t("Money in") }}</th><th>{{ t("Money out") }}</th><th>{{ t("Transfers") }}</th></tr></thead><tbody><template v-for="g in found.groups" :key="g.key"><tr v-for="(sums,code) in g.totals" :key="code"><td>{{ groupLabel(g) }}</td><td>{{g.count}}</td><td v-for="side in ['in','out','transfer']" :key="side">{{ nonzero(sums[side]) ? fmt(sums[side])+' '+code : '—' }}</td></tr></template></tbody></table></div>
            </template>
            <div v-for="g in visibleGroups" :key="(g.possible?'possible:':'')+g.date" class="day-group">
              <h3 v-if="g.first">{{ t("Possible matches, not in the totals") }}</h3>
              <span v-if="g.date" class="day-label">{{ dayLabel(g.date) }}</span>
              <div v-for="e in g.items" :key="e.id" class="tx-item">
                <button type="button" class="tx-row clickable" :aria-expanded="expanded===e.id" @click="expanded = expanded===e.id ? '' : e.id"><span class="avatar" :style="{background:e.view.direction==='transfer'?'#64748b':tint(e.view.category)}">{{ e.view.direction==='transfer' ? '⇄' : initials(e.view.category) }}</span><span class="tx-main">{{e.description}}<small>{{ e.view.direction==='transfer' ? e.view.account+' → '+e.view.category : t(e.view.category)+(e.view.account?' · '+e.view.account:'') }}<template v-if="e.reverses_id"> · {{ t("Correction") }}</template><template v-if="e.reversed"> · {{ t("Undone") }}</template><template v-if="!g.date"> · {{e.occurred_on}}</template></small></span><strong :class="e.view.direction">{{ signed(e.view) }}{{ fmt(e.view.amount) }} <small>{{e.view.currency}}</small></strong></button>
                <div v-if="g.possible" class="tx-decide"><small>{{ t(e.possible_because) }}</small><template v-if="found.payee"><button type="button" class="secondary small" :disabled="busy" @click="savePayee({confirm_events:[e.id]}, 'Counted for this payee.')">{{ t("Yes, count this one") }}</button><button v-if="e.printed_name" type="button" class="secondary small" :disabled="busy" @click="savePayee({add_names:[e.printed_name]}, 'Name saved.')">{{ t("Always count") }} “{{e.printed_name}}”</button><button type="button" class="quiet" :disabled="busy" @click="savePayee({reject_events:[e.id]}, 'Marked as someone else.')">{{ t("Someone else") }}</button></template></div>
                <div v-if="expanded===e.id" class="tx-detail">
                  <span>{{ t("Recorded by") }} {{e.actor}}<template v-if="e.booked_on!==e.occurred_on"> · {{ t("Bank date") }} {{e.booked_on}}</template><template v-if="e.counterparty || e.document?.party"> · {{ t("With") }} {{e.counterparty || e.document.party}}</template></span>
                  <form v-if="!e.reverses_id && !e.reversed && reversal.id===e.id" @submit.prevent="reverse" class="form-grid"><label>{{ t("Reason") }}<input :disabled="busy" v-model="reversal.reason" required></label><label>{{ t("Correction date") }}<input :disabled="busy" v-model="reversal.occurred_on" type="date" required></label><button :disabled="busy">{{ t("Undo transaction") }}</button><button type="button" class="quiet" @click="reversal.id=''">{{ t("Cancel") }}</button></form>
                  <button v-else-if="!e.reverses_id && !e.reversed" class="secondary small" @click="reversal.id=e.id">{{ t("Undo…") }}</button>
                </div>
              </div>
            </div>
            <p v-if="searching" class="muted">{{ t("Searching…") }}</p>
            <p v-else-if="!visibleEntries.length" class="muted">{{ t(txActive ? 'No matching transactions.' : 'No transactions yet.') }}</p>
            <button v-if="txActive && found?.next_cursor" class="secondary" @click="runSearch(found.next_cursor)" :disabled="searching">{{ t("Load more") }}</button>
            <button v-if="!txActive && eventCursor" class="secondary" @click="moreEvents" :disabled="busy">{{ t("Load more") }}</button>
          </section>
        </div>
        <div v-if="page==='Journal'"><section class="panel"><h2>{{ t("Record an occurrence") }}</h2><p>{{ t("Card purchases recognise the full expense once. Installments appear on the statement; payments reduce debt.") }}</p><form @submit.prevent="post"><div class="form-grid"><label>{{ t("Operation") }}<select :disabled="busy" :aria-label="t('Operation')" v-model="tx.kind"><option v-for="k in ['expense','income','card_purchase','transfer','debt_payment','refund','invoice','bill','invoice_payment','bill_payment','credit_note','loan_disbursement','opening','journal','fx','reimbursement']" :value="k" :key="k">{{ t(k.replaceAll('_',' ')) }}</option></select></label><label>{{ t("Description") }}<input :disabled="busy" v-model="tx.description" required maxlength="500"></label><label>{{ t("Occurrence date") }}<input :disabled="busy" v-model="tx.occurred_on" type="date" :max="localDate()" required></label><label>{{ t("Bank booking date (optional)") }}<input :disabled="busy" v-model="tx.booked_on" type="date" :max="localDate()"></label><label v-if="advanced && tx.kind!=='card_purchase'">{{ t("Printed statement date (optional)") }}<input :disabled="busy" v-model="tx.billed_on" type="date"></label></div>
          <label class="checkbox"><input :disabled="busy" v-model="advanced" type="checkbox"> {{ t("Multiple journal lines / tax / FX") }}</label><div v-if="!advanced" class="form-grid"><label>{{ t("Amount") }}<input :disabled="busy" v-model="tx.amount" inputmode="decimal" required :placeholder="language==='tr' ? '0,00' : '0.00'"></label><label>{{ t("Debit account") }}<select :disabled="busy" :aria-label="t('Debit account')" v-model="tx.debit" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in sameCurrencyAccounts" :value="a.id" :key="a.id">{{a.name}} · {{ t(a.account_type) }} · {{a.currency}}</option></select></label><label>{{ t("Credit account") }}<select :disabled="busy" :aria-label="t('Credit account')" v-model="tx.credit" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in sameCurrencyAccounts" :value="a.id" :key="a.id">{{a.name}} · {{ t(a.account_type) }} · {{a.currency}}</option></select></label></div>
          <div v-else><div v-for="(line,index) in lines" :key="index" class="form-grid"><label>{{ t("Account") }}<select :disabled="busy" :aria-label="t('Account')" v-model="line.account_id" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in accounts" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Side") }}<select :disabled="busy" :aria-label="t('Side')" v-model="line.side"><option>{{ t("debit") }}</option><option>{{ t("credit") }}</option></select></label><label>{{ t("Amount") }}<input :disabled="busy" v-model="line.amount" inputmode="decimal" required></label><button v-if="lines.length>2" class="quiet" type="button" @click="lines.splice(index,1)">{{ t("Remove line") }}</button></div><button class="quiet" type="button" @click="lines.push({account_id:'',side:'debit',amount:''})">{{ t("+ Add line") }}</button><p>{{ t("Balance debits and credits in every currency. Supply actual FX clearing and tax accounts; rates are never invented.") }}</p></div>
          <div v-if="['card_purchase','invoice','bill','loan_disbursement'].includes(tx.kind)" class="form-grid"><label>{{ t("Installments") }}<input :disabled="busy" v-model.number="tx.installments" type="number" min="1" max="600" required></label><label v-if="tx.kind==='card_purchase'">{{ t("First statement date (optional deferral)") }}<input :disabled="busy" v-model="tx.first_statement_on" type="date"></label><template v-else><label>{{ t("First due date") }}<input :disabled="busy" v-model="tx.first_due_on" type="date" required></label><label>{{ t("Document number") }}<input :disabled="busy" v-model="tx.document_number" maxlength="200"></label><label>{{ t("Customer / supplier") }}<input :disabled="busy" v-model="tx.party" maxlength="200"></label></template></div><div class="form-grid"><label>{{ t("Related original event (optional)") }}<select :disabled="busy" :aria-label="t('Related original event (optional)')" v-model="tx.related_event_id"><option value="">{{ t("No linked original") }}</option><option v-for="e in entries" :key="e.id" :value="e.id">{{e.description}} · {{e.occurred_on}}</option></select></label><label v-if="['credit_note','debt_payment','invoice_payment','bill_payment','reimbursement'].includes(tx.kind)">{{ t("Settle obligation (optional)") }}<select :disabled="busy" :aria-label="t('Settle obligation (optional)')" v-model="tx.allocation"><option value="">{{ t("No allocation") }}</option><option v-for="s in schedules.filter(s=>['scheduled','partial'].includes(s.status))" :key="s.id" :value="s.id">{{s.description}} · {{ fmt(s.remaining) }} {{s.currency}} · {{s.due_on}}</option></select></label></div><button :disabled="busy">{{ t("Post transaction") }}</button></form></section>
          <section v-if="reversal.id" class="panel"><h2>{{ t("Reverse an entry") }}</h2><form @submit.prevent="reverse" class="form-grid"><label>{{ t("Reason") }}<input :disabled="busy" v-model="reversal.reason" required></label><label>{{ t("Correction date") }}<input :disabled="busy" v-model="reversal.occurred_on" type="date" required></label><button :disabled="busy">{{ t("Post reversal") }}</button><button type="button" class="quiet" @click="reversal.id=''">{{ t("Cancel") }}</button></form><p>{{ t("The original stays in the journal. Linked payments must be reversed before their obligation.") }}</p></section>
          <section class="panel"><div class="panel-heading"><h2>{{ t("Posted journal") }}</h2><button class="quiet" @click="exportJournal">{{ t("Export loaded entries") }}</button></div><div v-for="e in entries" :key="e.id" class="entry"><div class="entry-heading"><span><strong>{{e.description}}</strong><small>{{e.occurred_on}} · {{ t(e.kind.replaceAll('_',' ')) }} · {{e.actor}}</small></span><button v-if="!e.reverses_id" class="quiet" @click="reversal.id=e.id">{{ t("Reverse") }}</button></div><div v-for="(l,index) in e.lines" :key="index" class="journal-line"><span>{{l.account}}<small>{{ t(l.side) }}</small></span><span>{{ fmt(l.amount) }} {{l.currency}}</span></div></div><p v-if="!entries.length">{{ t("No posted entries.") }}</p><button v-if="eventCursor" class="secondary" @click="moreEvents" :disabled="busy">{{ t("Load more") }}</button></section>
        </div>
        <div v-if="page==='Cards & statements'"><section class="panel"><h2>{{ t("Your card, your dates") }}</h2><p>{{ t("Add a liability account for each card under Accounts, then set its statement closing and payment rules here.") }}</p><label>{{ t("Card") }}<select :disabled="busy" :aria-label="t('Card')" v-model="cardId"><option value="" disabled>{{ t("Select card") }}</option><option v-for="c in cards" :key="c.id" :value="c.id">{{c.name}} · {{c.currency}}</option></select></label><form v-if="card" @submit.prevent="saveCalendar"><div class="form-grid"><label>{{ t("Unbilled principal account (optional)") }}<select :disabled="busy" v-model="calendarForm.unbilled_account_id"><option value="">{{ t("Native installment schedules only") }}</option><option v-for="a in cards.filter(a=>a.id!==cardId && a.currency===card?.currency)" :key="a.id" :value="a.id">{{a.name}}</option></select></label><label>{{ t("Statement closing day") }}<input :disabled="busy" v-model.number="calendarForm.closing_day" type="number" min="1" max="31" required></label><label>{{ t("Due-date rule") }}<select :disabled="busy" :aria-label="t('Due-date rule')" v-model="calendarForm.rule"><option value="day">{{ t("Day of month") }}</option><option value="offset">{{ t("Days after closing") }}</option></select></label><label v-if="calendarForm.rule==='day'">{{ t("Payment due day") }}<input :disabled="busy" v-model.number="calendarForm.due_day" type="number" min="1" max="31" required></label><label v-else>{{ t("Days after closing") }}<input :disabled="busy" v-model.number="calendarForm.due_offset" type="number" min="1" max="60" required></label></div><label v-if="calendarForm.expected_version">{{ t("Changes apply from closing month") }}<input :disabled="busy" v-model="calendarForm.effective_period" type="month" required></label><p>{{ t("Short months use their last day. Purchases booked on closing day are included; later bookings enter the next cycle.") }}</p><button :disabled="busy">{{ t("Save card dates") }}</button></form></section>
          <template v-if="statement"><div class="stats"><article><span>{{ t("Billed balance ·") }} {{statement.currency}}</span><strong>{{ fmt(statement.closing_billed_balance) }}</strong><small>{{ t("Closing") }} {{statement.closes_on}}</small></article><article><span>{{ t("Total card principal") }}</span><strong>{{ fmt(statement.total_principal_balance) }}</strong><small>{{ t("Unbilled principal:") }} {{ fmt(statement.unbilled_principal) }} {{statement.currency}}</small></article><article class="accent"><span>{{ t("Payment due") }}</span><strong class="date-stat">{{statement.due_on}}</strong><small>{{ t("Minimum:") }} {{statement.minimum_due === null ? t('Not supplied') : fmt(statement.minimum_due)}}</small></article></div><section class="panel"><h2>{{ t("Statement ·") }} {{period}}</h2><p>{{statement.opens_after}} {{ t("(exclusive) →") }} {{statement.closes_on}} {{ t("(inclusive) ·") }} {{ t(statement.status) }}</p><div v-for="(l,index) in statement.lines" :key="index" class="balance-row"><span>{{l.description}}<small>{{l.date}} · {{ t(l.kind) }}</small></span><strong>{{ fmt(l.amount) }} {{statement.currency}}</strong></div><p v-if="!statement.lines.length">{{ t("No known bookings in this cycle.") }}</p></section><section class="panel"><h2>{{ t("Dates printed on this statement") }}</h2><p>{{ t("Record bank-specific changes and figures for this month. A difference remains visible until you resolve it; a matching total alone does not prove reconciliation.") }}</p><form @submit.prevent="saveStatement"><div class="form-grid"><label>{{ t("Previous close") }}<input :disabled="busy" v-model="statementForm.opens_after" type="date" required></label><label>{{ t("Statement closes") }}<input :disabled="busy" v-model="statementForm.closes_on" type="date" required></label><label>{{ t("Payment due") }}<input :disabled="busy" v-model="statementForm.due_on" type="date" required></label><label>{{ t("Bank statement balance") }}<input :disabled="busy" v-model="statementForm.stated_balance" inputmode="decimal" :placeholder="t('Optional')"></label><label>{{ t("Minimum payment") }}<input :disabled="busy" v-model="statementForm.minimum_due" inputmode="decimal" :placeholder="t('Optional')"></label></div><p v-if="statement.difference!==null">{{ t("Calculated − bank:") }} <strong>{{ fmt(statement.difference) }} {{statement.currency}}</strong></p><button :disabled="busy">{{ t("Save statement details") }}</button></form></section></template></div>
        <div v-if="page==='Obligations'"><section v-if="paymentItem" class="panel"><h2>{{ t("Pay / receive ·") }} {{paymentItem.description}}</h2><form @submit.prevent="pay" class="form-grid"><label>{{ t("Bank / cash account") }}<select :disabled="busy" :aria-label="t('Bank / cash account')" v-model="paymentBank" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='asset'&&a.currency===paymentItem.currency)" :key="a.id" :value="a.id">{{a.name}}</option></select></label><label>{{ t("Amount") }}<input :disabled="busy" v-model="paymentAmount" required inputmode="decimal"></label><label>{{ t("Payment date") }}<input :disabled="busy" v-model="paymentDate" type="date" required></label><button :disabled="busy">{{ t("Record actual payment") }}</button><button type="button" class="quiet" @click="paymentItem=null">{{ t("Cancel") }}</button></form></section><section class="panel"><h2>{{ t("Installments, receivables & payables") }}</h2><p>{{ t("Scheduled amounts are commitments. They become payments only when you record an actual transfer.") }}</p><div class="table-scroll"><table><thead><tr><th>{{ t("Occurrence") }}</th><th>{{ t("Due") }}</th><th>{{ t("Amount") }}</th><th>{{ t("Remaining") }}</th><th>{{ t("Status") }}</th><th></th></tr></thead><tbody><tr v-for="s in schedules" :key="s.id"><td>{{s.description}}<small>{{ t("Installment") }} {{s.sequence}}<template v-if="s.statement_on"> {{ t("· Statement") }} {{s.statement_on}}</template></small></td><td>{{s.due_on}}</td><td>{{ fmt(s.amount) }} {{s.currency}}</td><td>{{ fmt(s.remaining) }} {{s.currency}}</td><td><span class="badge">{{ t(s.status) }}</span></td><td><button v-if="['scheduled','partial'].includes(s.status)" class="quiet" @click="selectPayment(s)">{{ t("Record payment") }}</button></td></tr></tbody></table></div><p v-if="!schedules.length">{{ t("No scheduled obligations.") }}</p><button v-if="scheduleCursor" class="secondary" @click="moreSchedules" :disabled="busy">{{ t("Load more") }}</button></section></div>
        <div v-if="page==='Plans'"><section class="panel"><h2>{{ t("Set a budget, recurring estimate or goal") }}</h2><p>{{ t("Plans never silently create posted transactions. Recurring estimates follow your selected frequency and anchor date.") }}</p><form @submit.prevent="addPlan" class="form-grid"><label>{{ t("Type") }}<select :disabled="busy" :aria-label="t('Type')" v-model="planForm.kind"><option>{{ t("budget") }}</option><option>{{ t("recurring") }}</option><option>{{ t("goal") }}</option></select></label><label v-if="planForm.kind==='recurring'">{{ t("Frequency") }}<select :disabled="busy" :aria-label="t('Frequency')" v-model="planForm.frequency"><option>{{ t("monthly") }}</option><option>{{ t("weekly") }}</option><option>{{ t("annual") }}</option></select></label><label>{{ t("Name") }}<input :disabled="busy" v-model="planForm.name" required></label><label>{{ t("Account") }}<select :disabled="busy" :aria-label="t('Account')" v-model="planForm.account_id" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in accounts" :key="a.id" :value="a.id">{{a.name}} · {{ t(a.account_type) }}</option></select></label><label>{{ t("Amount") }}<input :disabled="busy" v-model="planForm.amount" inputmode="decimal" required></label><label>{{ t("Starts") }}<input :disabled="busy" v-model="planForm.starts_on" type="date" required></label><label>{{ t("Ends (optional)") }}<input :disabled="busy" v-model="planForm.ends_on" type="date"></label><button :disabled="busy">{{ t("Save plan") }}</button></form></section><section class="panel"><h2>{{ t("Your plans") }}</h2><div v-for="p in plans" :key="p.id" class="balance-row"><span>{{p.name}}<small>{{ t(p.kind) }} · {{ fmt(p.amount) }} {{p.currency}} · {{ t(p.active?'active':'paused') }}</small></span><button class="quiet" @click="togglePlan(p)" :disabled="busy">{{ t(p.active?'Pause':'Resume') }}</button></div></section><section class="panel"><h2>{{ t("Forecast & budget comparison ·") }} {{period}}</h2><div v-for="(f,index) in forecast?.items" :key="index" class="balance-row"><span>{{f.name}}<small>{{ t(f.source) }} · {{f.date || period}}</small></span><strong>{{ fmt(f.amount) }} {{f.currency}}<small v-if="f.actual!==undefined">{{ t("Actual") }} {{ fmt(f.actual) }} {{ t("· Remaining") }} {{ fmt(f.remaining) }}</small></strong></div></section></div>
        <div v-if="page==='Import & history'"><section class="panel"><h2>{{ t("Import transactions") }}</h2><p>{{ t("Import your bank or card history from a spreadsheet. Download the template, fill one row per transaction, then choose the file.") }}</p><div class="format-guide"><div><code>date</code><span>{{ t("15.08.2026 or 2026-08-15") }}</span></div><div><code>description</code><span>{{ t("What it was") }}</span></div><div><code>amount</code><span>{{ t("Minus for money out (-1.250,50), plus for money in") }}</span></div><div><code>account</code><span>{{ t("Your bank, cash or card account") }}</span></div><div><code>category</code><span>{{ t("A spending or income category, or another of your accounts for transfers and card payments") }}</span></div><div><code>installments</code><span>{{ t("Optional, for card purchases") }}</span></div></div><p class="muted">{{ t("Accounts must already exist; new category names are added automatically. Importing the same file again does not record anything twice.") }}</p><div class="file-row"><label class="file-pick">{{ t("Choose CSV file") }}<input :disabled="busy" type="file" accept=".csv,.txt,text/csv" @change="chooseImportFile"></label><button type="button" class="secondary" @click="downloadImportTemplate" :disabled="busy">{{ t("Download template") }}</button><span v-if="csvFileName" class="file-name">{{csvFileName}}</span></div><form @submit.prevent="importCsv"><label>{{ t("CSV contents (from the file, or paste)") }}<textarea :disabled="busy" v-model="csvText" rows="8" required spellcheck="false"></textarea></label><button :disabled="busy">{{ t("Import") }}</button></form></section><details class="panel"><summary>{{ t("Preserved financial history") }}</summary><p>{{ t("Historical markdown and prototype records remain intact. They are excluded from these books until mapped to evidenced accounts and occurrences.") }}</p><button class="secondary" @click="loadLegacy" :disabled="busy">{{ t("Inspect historical sources") }}</button><details v-for="l in legacy" :key="l.source"><summary>{{l.source}}<small>{{l.disposition}}</small></summary><pre>{{l.original}}</pre></details></details></div>
        <div v-if="page==='Investments'">
          <section class="panel"><h2>{{ t("Acquire a cost lot") }}</h2><p>{{ t("Supply the actual quantity and native-currency cost from your broker. Create separate holding and cash asset accounts; record currency conversion separately.") }}</p><form @submit.prevent="buyInvestment"><div class="form-grid"><label>{{ t("Holding account") }}<select :disabled="busy" :aria-label="t('Holding account')" v-model="investment.holding_account_id" required><option value="" disabled>{{ t("Select asset") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='asset')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Cash account") }}<select :disabled="busy" :aria-label="t('Investment cash account')" v-model="investment.cash_account_id" required><option value="" disabled>{{ t("Select asset") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='asset')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Instrument / symbol") }}<input :disabled="busy" v-model="investment.instrument" required maxlength="120"></label><label>{{ t("Quantity") }}<input :disabled="busy" v-model="investment.quantity" inputmode="decimal" required></label><label>{{ t("Quantity decimal places") }}<input :disabled="busy" v-model.number="investment.unit_scale" type="number" min="0" max="8" required></label><label>{{ t("Purchase cost") }}<input :disabled="busy" v-model="investment.cost" inputmode="decimal" required></label><label>{{ t("Fee") }}<input :disabled="busy" v-model="investment.fee" inputmode="decimal" required></label><label>{{ t("Fee treatment") }}<select :disabled="busy" :aria-label="t('Fee treatment')" v-model="investment.fee_treatment"><option value="capitalize">{{ t("Add to cost basis") }}</option><option value="expense">{{ t("Expense separately") }}</option></select></label><label>{{ t("Fee expense account") }}<select :disabled="busy" :aria-label="t('Investment fee expense account')" v-model="investment.fee_account_id"><option value="">{{ t("Not needed if capitalized / zero") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='expense')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Acquisition date") }}<input :disabled="busy" v-model="investment.occurred_on" type="date" :max="localDate()" required></label></div><button :disabled="busy">{{ t("Record acquisition") }}</button></form></section>
          <section class="panel"><h2>{{ t("Sell from a specific lot") }}</h2><p>{{ t("You select the lot. Partial sales consume cost proportionally, with any remaining fraction carried to the final sale. Gains, losses and fees use your selected accounts.") }}</p><form @submit.prevent="sellInvestment"><div class="form-grid"><label>{{ t("Cost lot") }}<select :disabled="busy" :aria-label="t('Cost lot')" v-model="sale.lot_id" required><option value="" disabled>{{ t("Select lot") }}</option><option v-for="l in positions.lots" :key="l.id" :value="l.id">{{l.instrument}} · {{ fmt(l.quantity) }} · {{ fmt(l.cost) }} {{l.currency}} · {{l.id.slice(0,8)}}</option></select></label><label>{{ t("Cash account") }}<select :disabled="busy" :aria-label="t('Sale cash account')" v-model="sale.cash_account_id" required><option value="" disabled>{{ t("Select asset") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='asset')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Gain income account") }}<select :disabled="busy" :aria-label="t('Gain income account')" v-model="sale.gain_account_id" required><option value="" disabled>{{ t("Select income") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='income')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Loss expense account") }}<select :disabled="busy" :aria-label="t('Loss expense account')" v-model="sale.loss_account_id" required><option value="" disabled>{{ t("Select expense") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='expense')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Quantity sold") }}<input :disabled="busy" v-model="sale.quantity" inputmode="decimal" required></label><label>{{ t("Gross proceeds") }}<input :disabled="busy" v-model="sale.proceeds" inputmode="decimal" required></label><label>{{ t("Fee") }}<input :disabled="busy" v-model="sale.fee" inputmode="decimal" required></label><label>{{ t("Fee expense account") }}<select :disabled="busy" :aria-label="t('Sale fee expense account')" v-model="sale.fee_account_id"><option value="">{{ t("Not needed if zero") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='expense')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Sale date") }}<input :disabled="busy" v-model="sale.occurred_on" type="date" :max="localDate()" required></label></div><button :disabled="busy">{{ t("Record disposal") }}</button></form></section>
          <section class="panel"><h2>{{ t("Remaining cost lots ·") }} {{period}}</h2><div v-for="l in positions.lots" :key="l.id" class="balance-row"><span>{{l.instrument}} · {{l.account}}<small>{{ fmt(l.quantity) }} {{ t("units · Lot") }} {{l.id.slice(0,8)}}</small></span><strong>{{ fmt(l.cost) }} {{l.currency}}</strong></div><p v-if="!positions.lots.length">{{ t("No remaining tracked cost lots.") }}</p></section>
          <section class="panel"><h2>{{ t("Record a dated market value") }}</h2><p>{{ t("Enter the total market value of all units of one instrument in its holding account. Solus records the observation separately; it never guesses a quote or books unrealized gains as income.") }}</p><form @submit.prevent="saveValuation" class="form-grid"><label>{{ t("Holding account") }}<select :disabled="busy" :aria-label="t('Valuation holding account')" v-model="valuation.account_id" required><option value="" disabled>{{ t("Select asset") }}</option><option v-for="a in accounts.filter(a=>a.account_type==='asset')" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Instrument") }}<input :disabled="busy" v-model="valuation.instrument" required></label><label>{{ t("Observed date") }}<input :disabled="busy" v-model="valuation.as_of" type="date" required :max="localDate()"></label><label>{{ t("Total market value") }}<input :disabled="busy" v-model="valuation.value" inputmode="decimal" required></label><button :disabled="busy">{{ t("Save valuation") }}</button></form><div v-for="(v,index) in positions.valuations" :key="index" class="balance-row"><span>{{v.instrument}}<small>{{v.as_of}} · {{ t(v.status) }}</small></span><strong>{{ fmt(v.value) }} {{v.currency}}<small>{{ t("Unrealized at valuation") }} {{v.unrealized_at_valuation === null ? t('needs review') : fmt(v.unrealized_at_valuation)}}</small></strong></div></section>
        </div>
        <div v-if="page==='Reports'"><BookPosition :report="business" :t="t" :fmt="fmt" /><details class="panel"><summary>{{ t("Technical ledger totals") }}</summary><section class="panel"><h2>{{ t("Raw bookkeeping totals ·") }} {{period}}</h2><p>{{ t("These totals include incomplete migration offsets. Zero difference proves balanced entries, not a complete or correctly classified financial position.") }}</p><div v-for="(sheet,currency) in business?.balance_sheet" :key="currency"><h3>{{currency}}</h3><div v-for="(value,name) in sheet" :key="name" class="balance-row"><span>{{ t(name.replaceAll('_',' ')) }}</span><strong>{{ fmt(value) }}</strong></div></div></section></details><section class="panel"><h2>{{ t("Receivable & payable aging") }}</h2><p>{{ t("Open invoice and bill obligations at month end, after payments and credit notes.") }}</p><div class="table-scroll"><table><thead><tr><th>{{ t("Document") }}</th><th>{{ t("Type") }}</th><th>{{ t("Due") }}</th><th>{{ t("Remaining") }}</th><th>{{ t("Age") }}</th></tr></thead><tbody><tr v-for="(a,index) in business?.aging" :key="index"><td>{{a.description}}<small>{{a.document?.number}} · {{a.document?.party}}</small></td><td>{{ t(a.kind) }}</td><td>{{a.due_on}}</td><td>{{ fmt(a.remaining) }} {{a.currency}}</td><td>{{ t(a.bucket) }} {{ t("days") }}</td></tr></tbody></table></div><p v-if="!business?.aging?.length">{{ t("No open dated receivables or payables.") }}</p></section><section class="panel"><h2>{{ t("Reconciliation history") }}</h2><div v-for="r in reconciliations" :key="r.id" class="balance-row"><span>{{accounts.find(a=>a.id===r.account_id)?.name}}<small>{{r.opens_after}} → {{r.closes_on}}</small></span><strong>{{ t(r.status) }}</strong></div><p v-if="!reconciliations.length">{{ t("No statements reconciled yet.") }}</p></section></div>
        <details v-if="page==='Import & history'" class="panel"><summary>{{ t("Advanced: check a statement against your records") }}</summary><h2>{{ t("Reconcile a bank or card statement") }}</h2><p>{{ t("CSV headers: date,description,amount,event_ref. Positive values increase your asset or card debt; negative values decrease it. This process links existing entries automatically and never posts another copy.") }}</p><form @submit.prevent="reconcile"><div class="form-grid"><label>{{ t("Account") }}<select :disabled="busy" :aria-label="t('Reconciliation account')" v-model="recon.account_id" required><option value="" disabled>{{ t("Select account") }}</option><option v-for="a in accounts.filter(a=>['asset','liability'].includes(a.account_type))" :key="a.id" :value="a.id">{{a.name}} · {{a.currency}}</option></select></label><label>{{ t("Previous close") }}<input :disabled="busy" v-model="recon.opens_after" type="date" required></label><label>{{ t("Statement close") }}<input :disabled="busy" v-model="recon.closes_on" type="date" required></label><label>{{ t("Bank opening balance") }}<input :disabled="busy" v-model="recon.opening_balance" inputmode="decimal" required></label><label>{{ t("Bank closing balance") }}<input :disabled="busy" v-model="recon.closing_balance" inputmode="decimal" required></label></div><div class="file-row"><label class="file-pick">{{ t("Choose statement CSV") }}<input :disabled="busy" type="file" accept=".csv,.txt,text/csv" @change="chooseStatementFile"></label><button type="button" class="secondary" @click="downloadStatementTemplate" :disabled="busy">{{ t("Download template") }}</button><span v-if="statementFileName" class="file-name">{{statementFileName}}</span></div><label>{{ t("Statement rows") }}<textarea :disabled="busy" v-model="recon.original" rows="6" required></textarea></label><button :disabled="busy">{{ t("Reconcile statement") }}</button></form></details>
        <section v-if="page==='Period controls'" class="panel"><h2>{{ t("Close completed periods") }}</h2><p>{{ t("Closed through:") }} <strong>{{ t(book.closed_through || 'No period closed') }}</strong>{{ t(". Revision") }} {{book.revision}}.</p><p>{{ t("Closing blocks new postings and corrections dated on or before the cutoff. Reopening is explicit and leaves an audit receipt.") }}</p><form @submit.prevent="closePeriod()" class="form-grid"><label>{{ t("Close through") }}<input :disabled="busy" v-model="closeDate" type="date" required :max="localDate()"></label><button :disabled="busy">{{ t("Close period") }}</button><button v-if="book.closed_through" type="button" class="secondary" @click="closePeriod(true)" :disabled="busy">{{ t("Reopen periods") }}</button></form></section>
      </template>
      <footer>{{ t("Solus · Exact money. Preserved history.") }} <span>{{ t("Amounts stay in their native currency.") }}</span></footer>
    </main>
  </div>
</template>
