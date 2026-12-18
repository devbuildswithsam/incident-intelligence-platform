import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'

import { queryFormSchema, type QueryFormValues } from '../../schemas/knowledgeForms'

/** One text box and a button: the search box and the question box share it. */
export function QueryForm(props: {
  id: string
  label: string
  placeholder: string
  button: string
  pendingButton: string
  pending: boolean
  multiline?: boolean
  onSubmit: (text: string) => void
}) {
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<QueryFormValues>({
    resolver: zodResolver(queryFormSchema),
    defaultValues: { text: '' },
  })
  const submit = handleSubmit((values) => props.onSubmit(values.text.trim()))
  const field = {
    id: props.id,
    placeholder: props.placeholder,
    'aria-invalid': errors.text ? true : undefined,
    'aria-describedby': errors.text ? `${props.id}-error` : undefined,
    ...register('text'),
  }

  return (
    <form className="query-form" onSubmit={(event) => void submit(event)} noValidate>
      <label htmlFor={props.id}>{props.label}</label>
      <div className="query-form__row">
        {props.multiline ? <textarea rows={2} {...field} /> : <input type="search" {...field} />}
        <button type="submit" disabled={props.pending}>
          {props.pending ? props.pendingButton : props.button}
        </button>
      </div>
      {errors.text && (
        <p id={`${props.id}-error`} className="form-error" role="alert">
          {errors.text.message}
        </p>
      )}
    </form>
  )
}
