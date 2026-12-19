import { useState, type FormEvent } from 'react'

import { useMe } from '../auth/auth'
import { useApiTokens, useCreateApiToken, useRevokeApiToken } from '../hooks/useApiTokens'
import {
  DEFAULT_TOKEN_SCOPES,
  ROLE_PERMISSIONS,
  type ApiToken,
  type NewApiToken,
  type Permission,
} from '../types/auth'
import { formatTime } from '../utils/format'
import { LoadError } from './LoadError'

const EXPIRY_CHOICES: { label: string; days: number | null }[] = [
  { label: '30 days', days: 30 },
  { label: '90 days', days: 90 },
  { label: '1 year', days: 365 },
  { label: 'Never', days: null },
]

/**
 * "My API tokens" (OPS-88): personal tokens for scripts, CI and MCP clients,
 * sent as `Authorization: Bearer opk_...`. A token can do at most what you can,
 * limited to its scopes (IIAPP-6; read-only by default). It is shown once,
 * right after it's created; the server keeps only a hash.
 */
export function ApiTokensPanel() {
  const tokens = useApiTokens()
  const [created, setCreated] = useState<NewApiToken | null>(null)

  return (
    <section className="account-section" aria-labelledby="tokens-heading">
      <h2 id="tokens-heading">My API tokens</h2>
      <p className="muted">
        For scripts, CI and AI clients (Incident Intelligence&apos;s MCP server): send it as{' '}
        <code>Authorization: Bearer opk_…</code>. A token can only do what its scopes allow (and
        never more than you can). Revoke it when you no longer need it.
      </p>
      {created && <NewTokenNotice token={created} onDone={() => setCreated(null)} />}
      <NewTokenForm onCreated={setCreated} />
      {tokens.isPending && <p role="status">Loading tokens…</p>}
      {tokens.isError && <LoadError error={tokens.error} onRetry={() => void tokens.refetch()} />}
      {tokens.data && tokens.data.length === 0 && <p className="muted">No tokens yet.</p>}
      {tokens.data && tokens.data.length > 0 && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Token</th>
                <th>Scopes</th>
                <th>Expires</th>
                <th>Last used</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {tokens.data.map((token) => (
                <TokenRow key={token.id} token={token} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function NewTokenNotice({ token, onDone }: { token: NewApiToken; onDone: () => void }) {
  return (
    <div className="callout" role="status">
      <p>
        <strong>Copy your new token “{token.name}” now.</strong> It won&apos;t be shown again.
      </p>
      <pre aria-label="New token">{token.token}</pre>
      <div className="form-actions">
        <button type="button" className="button--secondary" onClick={onDone}>
          I&apos;ve copied it
        </button>
      </div>
    </div>
  )
}

function NewTokenForm({ onCreated }: { onCreated: (token: NewApiToken) => void }) {
  const create = useCreateApiToken()
  const [name, setName] = useState('')
  const [expiry, setExpiry] = useState('90 days')
  const [scopes, setScopes] = useState<Permission[]>([...DEFAULT_TOKEN_SCOPES])
  const [error, setError] = useState<string | null>(null)
  const role = useMe()?.user?.role
  // With sign-in off there's no role to limit the choice; the API decides.
  const choices = role ? ROLE_PERMISSIONS[role] : ROLE_PERMISSIONS.admin
  const toggle = (scope: Permission) =>
    setScopes((current) =>
      current.includes(scope) ? current.filter((s) => s !== scope) : [...current, scope],
    )

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const label = name.trim()
    if (!label) {
      setError('Give the token a name, e.g. "CI" or "Claude Desktop"')
      return
    }
    setError(null)
    // `null` means "never expires", so don't fall back with ?? here.
    const choice = EXPIRY_CHOICES.find((option) => option.label === expiry)
    const days = choice ? choice.days : 90
    create.mutate(
      { name: label, expiresInDays: days, scopes },
      {
        onSuccess: (token) => {
          setName('')
          onCreated(token)
        },
        onError: (failure) => setError(failure instanceof Error ? failure.message : 'Failed'),
      },
    )
  }

  return (
    <form className="token-form" aria-label="Create an API token" onSubmit={submit} noValidate>
      <div className="form-field">
        <label htmlFor="token-name">Token name</label>
        <input
          id="token-name"
          maxLength={100}
          value={name}
          aria-invalid={error ? true : undefined}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <div className="form-field">
        <label htmlFor="token-expiry">Expires after</label>
        <select
          id="token-expiry"
          value={expiry}
          onChange={(event) => setExpiry(event.target.value)}
        >
          {EXPIRY_CHOICES.map((choice) => (
            <option key={choice.label}>{choice.label}</option>
          ))}
        </select>
      </div>
      <fieldset className="form-field">
        <legend>Scopes</legend>
        {choices.map((scope) => (
          <label key={scope} className="checkbox">
            <input
              type="checkbox"
              checked={scopes.includes(scope)}
              onChange={() => toggle(scope)}
            />{' '}
            <code>{scope}</code>
          </label>
        ))}
      </fieldset>
      <div className="form-actions">
        <button type="submit" disabled={create.isPending}>
          {create.isPending ? 'Creating…' : 'Create token'}
        </button>
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}

function TokenRow({ token }: { token: ApiToken }) {
  const revoke = useRevokeApiToken()
  const state = token.revoked_at
    ? 'Revoked'
    : !token.active
      ? 'Expired'
      : token.expires_at
        ? formatTime(token.expires_at)
        : 'Never'
  return (
    <tr className={token.active ? undefined : 'muted'}>
      <td>{token.name}</td>
      <td>
        <code>{token.prefix}…</code>
      </td>
      <td>{token.scopes.join(', ')}</td>
      <td>{state}</td>
      <td>{token.last_used_at ? formatTime(token.last_used_at) : 'Never'}</td>
      <td className="row-actions">
        {token.active && (
          <button
            type="button"
            className="button--secondary"
            disabled={revoke.isPending}
            onClick={() => {
              if (window.confirm(`Revoke the token "${token.name}"? It stops working at once.`)) {
                revoke.mutate(token.id)
              }
            }}
          >
            Revoke
          </button>
        )}
      </td>
    </tr>
  )
}
