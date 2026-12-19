import { zodResolver } from '@hookform/resolvers/zod'
import { useState, type ReactNode } from 'react'
import { useForm } from 'react-hook-form'

import { useCan, useMe } from '../auth/auth'
import { LoadError } from '../components/LoadError'
import { useCreateUser, useSetUserPassword, useUpdateUser, useUsers } from '../hooks/useUsers'
import { newPassword, newUserSchema, type NewUserValues } from '../schemas/authForms'
import { ApiError } from '../services/api'
import { ROLES, type ManagedUser, type Role } from '../types/auth'
import { formatTime } from '../utils/format'

/**
 * Users (admins only, OPS-87): who can sign in, with which role. The backend
 * refuses changes that would leave no active admin, and every change is
 * audited.
 */
export function UsersPage() {
  const isAdmin = useCan('user:manage')
  const me = useMe()
  if (!me?.auth_enabled) {
    return (
      <section>
        <h1>Users</h1>
        <p className="muted">
          Sign-in is off (AUTH_ENABLED=false), so there are no users to manage.
        </p>
      </section>
    )
  }
  if (!isAdmin) {
    return (
      <section>
        <h1>Users</h1>
        <p role="alert">Only admins can manage users.</p>
      </section>
    )
  }
  return <UsersAdmin myId={me.user?.id ?? null} />
}

function UsersAdmin({ myId }: { myId: number | null }) {
  const users = useUsers()
  const [creating, setCreating] = useState(false)

  return (
    <section>
      <div className="page-header">
        <h1>Users</h1>
        {!creating && (
          <button type="button" onClick={() => setCreating(true)}>
            New user
          </button>
        )}
      </div>
      {creating && <NewUserForm onDone={() => setCreating(false)} />}
      {users.isPending && <p role="status">Loading users…</p>}
      {users.isError && <LoadError error={users.error} onRetry={() => void users.refetch()} />}
      {users.data && (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th>Last sign-in</th>
                <th>
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {users.data.map((user) => (
                <UserRow key={user.id} user={user} isMe={user.id === myId} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function UserRow({ user, isMe }: { user: ManagedUser; isMe: boolean }) {
  const update = useUpdateUser()
  const setPassword = useSetUserPassword()
  const [message, setMessage] = useState<string | null>(null)

  const change = (changes: { role?: Role; is_active?: boolean }) => {
    setMessage(null)
    update.mutate(
      { id: user.id, changes },
      { onError: (error) => setMessage(error instanceof Error ? error.message : 'Failed') },
    )
  }

  const resetPassword = () => {
    const password = window.prompt(`New password for ${user.email} (12+ characters):`)
    if (password === null) return
    const check = newPassword.safeParse(password)
    if (!check.success) {
      setMessage(check.error.issues[0]?.message ?? 'Too weak')
      return
    }
    setPassword.mutate(
      { id: user.id, password },
      {
        onSuccess: () => setMessage('Password set. Their sessions were ended.'),
        onError: (error) => setMessage(error instanceof Error ? error.message : 'Failed'),
      },
    )
  }

  return (
    <tr>
      <td>
        {user.display_name}
        {isMe && <span className="muted"> (you)</span>}
      </td>
      <td>{user.email}</td>
      <td>
        <label className="visually-hidden" htmlFor={`role-${user.id}`}>
          Role of {user.email}
        </label>
        <select
          id={`role-${user.id}`}
          value={user.role}
          disabled={update.isPending}
          onChange={(event) => change({ role: event.target.value as Role })}
        >
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {role}
            </option>
          ))}
        </select>
      </td>
      <td>{user.is_active ? 'Active' : 'Deactivated'}</td>
      <td>{user.last_login_at ? formatTime(user.last_login_at) : 'Never'}</td>
      <td className="row-actions">
        <button
          type="button"
          className="button--secondary"
          disabled={update.isPending}
          onClick={() => change({ is_active: !user.is_active })}
        >
          {user.is_active ? 'Deactivate' : 'Reactivate'}
        </button>
        <button type="button" className="button--secondary" onClick={resetPassword}>
          Set password
        </button>
        {message && (
          <p className="form-error" role="alert">
            {message}
          </p>
        )}
      </td>
    </tr>
  )
}

function NewUserForm({ onDone }: { onDone: () => void }) {
  const create = useCreateUser()
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<NewUserValues>({
    resolver: zodResolver(newUserSchema),
    defaultValues: { email: '', display_name: '', role: 'engineer', password: '' },
  })

  const submit = handleSubmit(async (values) => {
    try {
      await create.mutateAsync({
        email: values.email.trim(),
        password: values.password,
        role: values.role,
        display_name: values.display_name.trim() || undefined,
      })
      onDone()
    } catch (error) {
      const field = error instanceof ApiError ? Object.keys(error.fieldErrors)[0] : undefined
      if (field === 'password' || field === 'email') {
        setError(field, { message: (error as ApiError).fieldErrors[field] })
      } else {
        setError('root.server', {
          message: error instanceof Error ? error.message : 'Creating the user failed',
        })
      }
    }
  })

  const field = (name: keyof NewUserValues, label: string, input: ReactNode) => (
    <div className="form-field">
      <label htmlFor={`user-${name}`}>{label}</label>
      {input}
      {errors[name] && (
        <p className="form-error" role="alert">
          {errors[name].message}
        </p>
      )}
    </div>
  )

  return (
    <form
      className="incident-form panel"
      aria-label="New user"
      onSubmit={(event) => void submit(event)}
      noValidate
    >
      <div className="form-row">
        {field('email', 'Email', <input id="user-email" type="email" {...register('email')} />)}
        {field(
          'display_name',
          'Display name (optional)',
          <input id="user-display_name" {...register('display_name')} />,
        )}
      </div>
      <div className="form-row">
        {field(
          'role',
          'Role',
          <select id="user-role" {...register('role')}>
            {ROLES.map((role) => (
              <option key={role} value={role}>
                {role}
              </option>
            ))}
          </select>,
        )}
        {field(
          'password',
          'First password (12+ characters)',
          <input
            id="user-password"
            type="password"
            autoComplete="new-password"
            {...register('password')}
          />,
        )}
      </div>
      {errors.root?.server && (
        <p className="form-error" role="alert">
          {errors.root.server.message}
        </p>
      )}
      <div className="form-actions">
        <button type="submit" disabled={isSubmitting}>
          Create user
        </button>
        <button type="button" className="button--secondary" onClick={onDone}>
          Cancel
        </button>
      </div>
    </form>
  )
}
