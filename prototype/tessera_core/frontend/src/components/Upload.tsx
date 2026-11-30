import { useRef, useState } from 'react'
import { api } from '../api/client'
import { useChange } from '../state'

type Preview = {
  kind: 'courses' | 'professors'; headers: string[]; shapes: Record<string, string>; mapping: Record<string, string>
  unsure: string[]; source: string; skipped_above_header: string[]; rows: number
  problems: { row: number; issue: string }[]; summary: Record<string, Record<string, unknown>>; fields: string[]
}

const LABEL: Record<string, string> = {
  course: 'course code', title: 'course title', section: 'section number', sections: 'number of sections',
  instructor: 'professor (full name)', name: 'professor (full name)', first_name: 'first name', last_name: 'last name',
  rank: 'rank', can_teach: 'courses they can teach', type: 'type (lecture/lab)', ignore: '— ignore —',
}

/** "Upload any file": the agent proposes which column is what (from headers + shapes only); you check it. */
export function UploadButton({ label = 'Upload any file (Excel/CSV)' }: { label?: string }) {
  const ref = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<{ name: string; b64: string } | null>(null)
  const [pv, setPv] = useState<Preview | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const change = useChange()

  const preview = async (f: { name: string; b64: string }, fix?: { kind: string; mapping: Record<string, string> }) => {
    setBusy(true); setErr('')
    const { data, error } = await api.POST('/api/upload/preview', {
      body: { filename: f.name, content_base64: f.b64, ...(fix ? { kind: fix.kind as 'courses' | 'professors', mapping: fix.mapping } : {}) },
    })
    setBusy(false)
    if (data) setPv(data as unknown as Preview); else setErr(String((error as { detail?: string })?.detail ?? 'Could not read the file'))
  }
  const pick = async (f: File) => {
    const buf = new Uint8Array(await f.arrayBuffer())
    let bin = ''
    buf.forEach((b) => { bin += String.fromCharCode(b) })
    const x = { name: f.name, b64: btoa(bin) }
    setFile(x); setPv(null); preview(x)
  }
  const close = () => { setFile(null); setPv(null); setErr('') }

  return (
    <>
      <button className="btn" onClick={() => ref.current?.click()}>{label}</button>
      <input ref={ref} type="file" accept=".csv,.xlsx,text/csv" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) pick(f) }} />
      {file && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30" role="dialog" aria-modal>
          <div className="flex max-h-[88vh] w-[760px] flex-col rounded-[3px] bg-white shadow-xl">
            <div className="border-b border-line px-4 py-3 text-[14px] font-semibold text-ink">Upload: {file.name}</div>
            <div className="overflow-y-auto px-4 py-3 text-[12px]">
              {busy && <div className="text-muted">Reading the file… (the agent sees only column headers and what the values look like, never the values)</div>}
              {err && <div className="text-brand">{err}</div>}
              {pv && <>
                <div className="mb-2">
                  This looks like a list of
                  <select className="field mx-1" value={pv.kind} onChange={(e) => preview(file, { kind: e.target.value, mapping: pv.mapping })}>
                    <option value="courses">courses</option><option value="professors">professors</option>
                  </select>
                  · {pv.rows} rows · columns {pv.source}.
                  {pv.skipped_above_header.length > 0 && <span className="text-muted"> Skipped above the header: “{pv.skipped_above_header.join(' / ')}”.</span>}
                </div>
                <table className="mb-2 w-full text-[12px]">
                  <thead><tr className="bg-strip text-left text-muted"><th className="px-2 py-1">Column in the file</th><th>What the values look like</th><th>Means</th></tr></thead>
                  <tbody>
                    {pv.headers.map((h) => (
                      <tr key={h} className={`border-t border-line ${pv.unsure.includes(h) ? 'bg-[#fff1e0]' : ''}`}>
                        <td className="px-2 py-1 font-semibold text-ink">{h}</td>
                        <td className="text-muted">{pv.shapes[h]}</td>
                        <td>
                          <select className="field" value={pv.mapping[h] ?? 'ignore'} aria-label={`${h} means`}
                            onChange={(e) => preview(file, { kind: pv.kind, mapping: { ...pv.mapping, [h]: e.target.value } })}>
                            {pv.fields.map((f) => <option key={f} value={f}>{LABEL[f] ?? f}</option>)}
                          </select>
                          {pv.unsure.includes(h) && <span className="ml-1 text-[11px] text-[#b35c00]">please check</span>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="mb-1 font-semibold text-ink">What will be added ({Object.keys(pv.summary).length})</div>
                <div className="max-h-40 overflow-y-auto rounded-[2px] border border-line px-2 py-1">
                  {Object.entries(pv.summary).map(([k, v]) => (
                    <div key={k}><b>{k}</b> <span className="text-muted">{Object.entries(v).map(([a, b]) => `${a}: ${Array.isArray(b) ? b.join(', ') || '—' : b || '—'}`).join(' · ')}</span></div>
                  ))}
                </div>
                {pv.problems.length > 0 && <div className="mt-2 text-[#b35c00]">
                  {pv.problems.length} row(s) will be left out: {pv.problems.slice(0, 6).map((p) => `row ${p.row}: ${p.issue}`).join('; ')}
                </div>}
              </>}
            </div>
            <div className="flex justify-end gap-2 border-t border-line bg-strip px-4 py-2">
              <button className="btn" onClick={close}>Cancel</button>
              <button className="btn-primary" disabled={!pv || busy || change.isPending}
                onClick={() => pv && change.mutate(() => api.POST('/api/upload/apply', { body: { filename: file.name, content_base64: file.b64, kind: pv.kind, mapping: pv.mapping } }), { onSuccess: close })}>
                Add to the {pv?.kind ?? 'workspace'}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
