// The only launch actions Solus accepts. Links carry a screen name, never figures.
const actions = {
  spend: {page: 'Transactions', mode: 'out'}, income: {page: 'Transactions', mode: 'in'},
  transactions: {page: 'Transactions'}, import: {page: 'Import & history'},
}
export function launchAction(url) {
  try {
    const query = new URL(url, 'https://solus.invalid').searchParams, name = query.get('action')
    return Object.hasOwn(actions, name) ? {...actions[name], shared: name === 'import' && query.get('shared') === '1'} : null
  } catch { return null }
}
