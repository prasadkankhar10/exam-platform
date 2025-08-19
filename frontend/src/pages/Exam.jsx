import React, { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { startExam, submitAnswers, submitMcq, submitLabFile, API_BASE, listExams, getQuestions, listMcq, listLabTasks, getAttemptSummary, validateSection } from '../services/api'
import { useAuth, useExam } from '../store'
import AntiCheatGuard from '../components/AntiCheatGuard'

function useTimer(startedAt, durationSec, onExpire) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 500)
    return () => clearInterval(id)
  }, [])
  const remaining = useMemo(() => {
    if (!startedAt) return durationSec
    const elapsed = Math.floor((now - startedAt) / 1000)
    return Math.max(0, durationSec - elapsed)
  }, [now, startedAt, durationSec])
  useEffect(() => { if (remaining === 0 && onExpire) onExpire() }, [remaining, onExpire])
  return remaining
}

export default function Exam() {
  const { token } = useAuth()
  const navigate = useNavigate()
  const { startedAt, start, answers, setAnswer, reset, durationSec, attemptId, examMeta } = useExam()
  const [questions, setQuestions] = useState([])
  const [mcqs, setMcqs] = useState([])
  const [mcqSel, setMcqSel] = useState({}) // { [qid]: index }
  const [labTasks, setLabTasks] = useState([])
  const [labFiles, setLabFiles] = useState({}) // { [taskId]: File }
  const [labUploaded, setLabUploaded] = useState({}) // { [taskId]: { filename, at } }
  const [fileInputKeys, setFileInputKeys] = useState({}) // { [taskId]: number } to reset inputs
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [violations, setViolations] = useState(0)
  // Section flow
  const [section, setSection] = useState('mcq') // 'mcq' | 'scenario' | 'lab' | 'done'
  const [mcqIdx, setMcqIdx] = useState(0)
  const [scenarioIdx, setScenarioIdx] = useState(0)
  const [labIdx, setLabIdx] = useState(0)
  const [mcqSubmitted, setMcqSubmitted] = useState(false)
  const [scenarioSubmitted, setScenarioSubmitted] = useState(false)
  const [labSubmitted, setLabSubmitted] = useState(false)
  const [finalResult, setFinalResult] = useState(null)
  const [mcqResult, setMcqResult] = useState(null)
  const [scenarioResult, setScenarioResult] = useState(null)
  const [showReview, setShowReview] = useState(false)
  const [finalizing, setFinalizing] = useState(false)
  const extractErr = (e) => {
    try {
      if (e?.response?.data?.detail) return String(e.response.data.detail)
      if (e?.response?.data && typeof e.response.data === 'string') return e.response.data
      if (e?.message) return e.message
    } catch {}
    return 'Unknown error'
  }

  useEffect(() => {
    if (!token) navigate('/login')
  }, [token])

  useEffect(() => {
    (async () => {
      try {
        // Try exam session first
        const exams = await listExams()
        if (exams && exams.length > 0) {
          const ex = exams[0]
          const started = await startExam(ex.id)
          setQuestions(started.scenario_questions || [])
          setMcqs(started.mcq_questions || [])
          setLabTasks(started.lab_tasks || [])
          const maxDur = Math.max(
            started.exam?.duration_scenario || 0,
            started.exam?.duration_mcq || 0,
            started.exam?.duration_lab || 0,
          ) || 15*60
          start(started.attempt_id, maxDur, started.exam)
        } else {
          // Fallback to legacy free-form mode
          const [qs, mqs, labs] = await Promise.all([
            getQuestions(),
            listMcq(),
            listLabTasks(),
          ])
          setQuestions(qs)
          setMcqs(mqs)
          setLabTasks(labs)
          if (!startedAt) start(null, 15*60, null)
        }
      } catch (e) {
        // As last resort fallback to legacy mode
        try {
          const [qs, mqs, labs] = await Promise.all([
            getQuestions(),
            listMcq(),
            listLabTasks(),
          ])
          setQuestions(qs)
          setMcqs(mqs)
          setLabTasks(labs)
          if (!startedAt) start(null, 15*60, null)
        } catch (e2) {
          setError('Failed to load questions')
        }
      } finally {
        setLoading(false)
      }
    })()
  }, [])

  const onExpire = () => {
    // Auto-advance or attempt finalize
    if (!mcqSubmitted) handleSubmitMcq()
    else if (!scenarioSubmitted) handleSubmitScenario()
    else if (!labSubmitted) alert('Time up. Please upload lab if possible; admin can grade later.')
  }
  const remaining = useTimer(startedAt, durationSec, onExpire)

  const onViolation = () => setViolations((v)=>v+1)

  const handleSubmitScenario = async () => {
    // Local validate 75% answered (persisted validate happens after submit via summary if needed)
    const answered = questions.filter(q => ((answers[q.id] || '').trim().length > 0)).length
    const total = questions.length || 0
    if (total > 0 && (answered / total) < 0.75) {
      alert('Please answer at least 75% of scenario questions')
      return
    }
    const payload = questions.map(q => ({ question_id: q.id, response: answers[q.id] || '' }))
    try {
      const res = await submitAnswers(payload, attemptId)
      setScenarioResult(res)
      setScenarioSubmitted(true)
      setSection('lab')
    } catch (e) {
      alert('Scenario submit failed')
    }
  }

  const handleSubmitMcq = async () => {
    // Local validate 75% answered
    const answeredCount = Object.values(mcqSel).filter(v => typeof v === 'number' && !Number.isNaN(v)).length
    const total = mcqs.length || 0
    if (total > 0 && (answeredCount / total) < 0.75) {
      alert('Please answer at least 75% of MCQs')
      return
    }
    const answersPayload = Object.entries(mcqSel)
      .filter(([qid, idx]) => typeof idx === 'number' && !Number.isNaN(idx))
      .map(([qid, idx]) => ({ question_id: Number(qid), selected_index: idx }))
    try {
      const res = await submitMcq(answersPayload, attemptId)
      setMcqResult(res)
      setMcqSubmitted(true)
      setSection('scenario')
    } catch (e) {
      alert('MCQ submit failed')
    }
  }

  const onMcqNext = async () => {
    if (mcqIdx < mcqs.length - 1) {
      setMcqIdx(Math.min(mcqs.length - 1, mcqIdx + 1))
    } else {
      await handleSubmitMcq()
    }
  }

  const onUploadLab = async (taskId) => {
    const file = labFiles[taskId]
    if (!file) { alert('Pick a file to upload'); return }
    try {
      await submitLabFile(taskId, file, attemptId)
  setLabUploaded({ ...labUploaded, [taskId]: { filename: file.name, at: Date.now() } })
  // Clear file selection for this task (reset input via key)
  setLabFiles({ ...labFiles, [taskId]: null })
  setFileInputKeys({ ...fileInputKeys, [taskId]: Date.now() })
  alert('Uploaded for this lab task')
    } catch (e) {
      alert('Upload failed')
    }
  }

  const onScenarioNext = async () => {
    if (scenarioIdx < questions.length - 1) {
      setScenarioIdx(Math.min(questions.length - 1, scenarioIdx + 1))
    } else {
      await handleSubmitScenario()
    }
  }

  const onLabNext = async () => {
    if (!labCurrent) return
    const taskId = labCurrent.id
    // Auto-upload if a file is selected and not uploaded yet
    if (labFiles[taskId] && !labUploaded[taskId]) {
      try { await onUploadLab(taskId) } catch {}
    }
    setLabIdx(Math.min(labTasks.length - 1, labIdx + 1))
  }

  const handleFinishLabAndShowResult = async () => {
    const uploadedCount = Object.keys(labUploaded).length
    const total = labTasks.length || 0
    if (total > 0 && (uploadedCount / total) < 0.75) {
      alert('Please submit at least 75% of lab tasks')
      return
    }
    setLabSubmitted(true)
    // Fetch attempt summary and show confirmation; results page is only a summary here
    try {
      const summary = await getAttemptSummary(attemptId)
      setFinalResult(summary)
      setSection('done')
    } catch {
      setSection('done')
    }
  }

  const onDownloadResource = async (task) => {
    const host = window.location.hostname
    const candidates = [
      `https://${host}:8000${task.resource_url}`,
      `${API_BASE}${task.resource_url}`,
    ]
    for (const url of candidates) {
      try {
        const resp = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
        if (!resp.ok) continue
        const blob = await resp.blob()
        const disp = resp.headers.get('content-disposition') || ''
        let filename = `${task.title || 'resource'}`
        const match = /filename\*=UTF-8''([^;]+)|filename=\"?([^\";]+)\"?/i.exec(disp)
        if (match) filename = decodeURIComponent(match[1] || match[2])
        const link = document.createElement('a')
        link.href = URL.createObjectURL(blob)
        link.download = filename
        document.body.appendChild(link)
        link.click()
        link.remove()
        return
      } catch {}
    }
    alert('Unable to download resource')
  }

  if (loading) return <div>Loading…</div>
  if (error) return <div className="text-red-600">{error}</div>

  // Helpers for navigation & rendering current items per section
  const mcqCurrent = mcqs[mcqIdx]
  const scenarioCurrent = questions[scenarioIdx]
  const labCurrent = labTasks[labIdx]

  return (
    <div>
      <AntiCheatGuard onViolation={onViolation} />
      <div className="flex items-center justify-between mb-3">
        <div className="text-sm text-gray-600">Anti-cheat violations: {violations}</div>
        <div className="font-mono">Time left: {Math.floor(remaining/60)}:{String(remaining%60).padStart(2,'0')}</div>
      </div>
      {/* Section tabs: allow switching anytime */}
      <div className="flex gap-2 mb-4 text-sm">
        <button className={`px-3 py-1 rounded ${section==='mcq'?'bg-blue-600 text-white':'bg-gray-200'}`} onClick={()=>setSection('mcq')}>MCQ</button>
        <button className={`px-3 py-1 rounded ${section==='scenario'?'bg-blue-600 text-white':'bg-gray-200'}`} onClick={()=>setSection('scenario')}>Scenario</button>
        <button className={`px-3 py-1 rounded ${section==='lab'?'bg-blue-600 text-white':'bg-gray-200'}`} onClick={()=>setSection('lab')}>Lab</button>
      </div>

      <div className="grid md:grid-cols-4 gap-4">
        {/* Navigator */}
        <div className="md:col-span-1">
          <div className="card sticky top-4 max-h-[80vh] overflow-auto">
            <h3 className="font-semibold mb-2">Navigator</h3>
            <div className="text-xs text-gray-600 mb-2">Jump to any question in any section.</div>
            <div className="space-y-3 text-sm">
              <div>
                <div className="font-semibold mb-1">MCQ ({Object.keys(mcqSel).length}/{mcqs.length})</div>
                <div className="flex flex-wrap gap-2">
                  {mcqs.map((q, i)=>{
                    const answered = mcqSel[q.id] !== undefined
                    return (
                      <button key={q.id}
                        className={`px-2 py-1 rounded border ${answered? 'bg-green-50 border-green-400 text-green-700' : 'bg-gray-50 border-gray-300 text-gray-700'} ${section==='mcq' && mcqIdx===i? 'ring-2 ring-blue-400' : ''}`}
                        onClick={()=>{ setSection('mcq'); setMcqIdx(i) }}>
                        {i+1}
                      </button>
                    )
                  })}
                </div>
              </div>
              <div>
                <div className="font-semibold mb-1">Scenario ({Object.values(answers).filter(v=> (v||'').trim().length>0).length}/{questions.length})</div>
                <div className="flex flex-wrap gap-2">
                  {questions.map((q, i)=>{
                    const val = (answers[q.id]||'').trim()
                    const done = val.length>0
                    return (
                      <button key={q.id}
                        className={`px-2 py-1 rounded border ${done? 'bg-green-50 border-green-400 text-green-700' : 'bg-gray-50 border-gray-300 text-gray-700'} ${section==='scenario' && scenarioIdx===i? 'ring-2 ring-blue-400' : ''}`}
                        onClick={()=>{ setSection('scenario'); setScenarioIdx(i) }}>
                        {i+1}
                      </button>
                    )
                  })}
                </div>
              </div>
              <div>
                <div className="font-semibold mb-1">Lab ({Object.keys(labUploaded).length}/{labTasks.length})</div>
                <div className="flex flex-wrap gap-2">
                  {labTasks.map((t, i)=>{
                    const uploaded = !!labUploaded[t.id]
                    return (
                      <button key={t.id}
                        className={`px-2 py-1 rounded border ${uploaded? 'bg-green-50 border-green-400 text-green-700' : 'bg-gray-50 border-gray-300 text-gray-700'} ${section==='lab' && labIdx===i? 'ring-2 ring-blue-400' : ''}`}
                        onClick={()=>{ setSection('lab'); setLabIdx(i) }}>
                        {i+1}
                      </button>
                    )
                  })}
                </div>
              </div>
              <div className="pt-2 border-t">
                <button className="btn w-full" onClick={()=>setShowReview(true)}>Review & Submit</button>
              </div>
            </div>
          </div>
        </div>

        {/* Main working area */}
        <div className="md:col-span-3">
          {section==='mcq' && (
            <div className="card">
              <div className="font-semibold mb-2">MCQ ({mcqIdx+1} / {mcqs.length})</div>
              {mcqCurrent ? (
                <div>
                  <div className="mb-2 whitespace-pre-wrap">{mcqCurrent.prompt}</div>
                  <div className="space-y-2">
                    {mcqCurrent.options.map((opt, idx) => (
                      <label key={idx} className="flex items-center gap-2">
                        <input type="radio" name={`mcq-${mcqCurrent.id}`} checked={mcqSel[mcqCurrent.id]===idx} onChange={()=>setMcqSel({ ...mcqSel, [mcqCurrent.id]: idx })} />
                        <span>{opt}</span>
                      </label>
                    ))}
                  </div>
                  <div className="flex gap-2 mt-4">
                    <button className="btn" onClick={()=>setMcqIdx(Math.max(0, mcqIdx-1))}>Previous</button>
                    <button className="btn" onClick={onMcqNext}>Skip/Next</button>
                    <div className="flex-1" />
                    <button className="btn" onClick={handleSubmitMcq}>Submit MCQ Section</button>
                  </div>
                </div>
              ) : <div>No MCQs</div>}
            </div>
          )}

          {section==='scenario' && (
            <div className="card">
              <div className="font-semibold mb-2">Scenario ({scenarioIdx+1} / {questions.length})</div>
              {scenarioCurrent ? (
                <div>
                  <div className="mb-2 whitespace-pre-wrap">{scenarioCurrent.prompt}</div>
                  <textarea className="input min-h-[160px]" value={answers[scenarioCurrent.id]||''} onChange={(e)=>setAnswer(scenarioCurrent.id, e.target.value)} />
                  <div className="flex gap-2 mt-4">
                    <button className="btn" onClick={()=>setScenarioIdx(Math.max(0, scenarioIdx-1))}>Previous</button>
                    <button className="btn" onClick={onScenarioNext}>Skip/Next</button>
                    <div className="flex-1" />
                    <button className="btn" onClick={handleSubmitScenario}>Submit Scenario Section</button>
                  </div>
                </div>
              ) : <div>No Scenario Questions</div>}
            </div>
          )}

          {section==='lab' && (
            <div className="card">
              <div className="font-semibold mb-2">Lab ({labIdx+1} / {labTasks.length})</div>
              {labCurrent ? (
                <div>
                  <div className="mb-2 whitespace-pre-wrap">{labCurrent.instructions}</div>
                  {labCurrent.resource_url && (
                    <button type="button" className="text-blue-600" onClick={()=>onDownloadResource(labCurrent)}>Download resource</button>
                  )}
                  <div className="mt-2 flex items-center gap-2">
                    <input key={fileInputKeys[labCurrent.id]||0} type="file" onChange={(e)=>setLabFiles({ ...labFiles, [labCurrent.id]: e.target.files?.[0] || null })} />
                    <button className="btn" onClick={()=>onUploadLab(labCurrent.id)}>Upload</button>
                  </div>
                  <div className="text-sm text-gray-600 mt-1">
                    Selected: {labFiles[labCurrent.id]?.name || 'None'}
                    {labUploaded[labCurrent.id] && (
                      <span className="ml-3 text-green-700">Uploaded: {labUploaded[labCurrent.id].filename}</span>
                    )}
                  </div>
                  <div className="flex gap-2 mt-4">
                    <button className="btn" onClick={()=>setLabIdx(Math.max(0, labIdx-1))}>Previous</button>
                    <button className="btn" onClick={onLabNext}>Skip/Next</button>
                    <div className="flex-1" />
                    <button className="btn" onClick={()=>setShowReview(true)}>See progress</button>
                  </div>
                </div>
              ) : <div>No Lab Tasks</div>}
            </div>
          )}

          {showReview && (
            <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50">
              <div className="bg-white rounded shadow max-w-3xl w-[90%] p-4">
                <h3 className="font-semibold text-lg mb-2">Review your progress</h3>
                <div className="grid md:grid-cols-3 gap-4 text-sm">
                  <div>
                    <div className="font-semibold mb-1">MCQ ({Object.keys(mcqSel).length}/{mcqs.length})</div>
                    <ul className="max-h-48 overflow-auto border rounded p-2">
                      {mcqs.map((q, i)=> (
                        <li key={q.id} className={mcqSel[q.id]!==undefined? 'text-green-700' : 'text-gray-500'}>
                          Q{i+1}: {mcqSel[q.id]!==undefined? 'Answered' : 'Left'}
                        </li>
                      ))}
                    </ul>
                  </div>
                  <div>
                    <div className="font-semibold mb-1">Scenario ({Object.values(answers).filter(v=> (v||'').trim().length>0).length}/{questions.length})</div>
                    <ul className="max-h-48 overflow-auto border rounded p-2">
                      {questions.map((q, i)=> {
                        const val = (answers[q.id]||'').trim();
                        const done = val.length>0;
                        return <li key={q.id} className={done? 'text-green-700' : 'text-gray-500'}>Q{i+1}: {done? 'Answered' : 'Left'}</li>
                      })}
                    </ul>
                  </div>
                  <div>
                    <div className="font-semibold mb-1">Lab ({Object.keys(labUploaded).length}/{labTasks.length})</div>
                    <ul className="max-h-48 overflow-auto border rounded p-2">
                      {labTasks.map((t, i)=> (
                        <li key={t.id} className={labUploaded[t.id]? 'text-green-700' : 'text-gray-500'}>
                          Task {i+1}: {labUploaded[t.id]? 'Uploaded' : (labFiles[t.id]? 'Selected (not uploaded)' : 'Not uploaded')}
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
                <div className="flex gap-2 mt-4 justify-end">
                  <button className="btn" onClick={()=>setShowReview(false)}>Back</button>
                  <button className="btn" disabled={finalizing} onClick={async()=>{
                    setFinalizing(true)
                    try {
                      // Ensure MCQ section submitted if pending
                      if (!mcqSubmitted) {
                        const mcqAnswered = Object.values(mcqSel).filter(v => typeof v === 'number' && !Number.isNaN(v)).length
                        if (mcqs.length > 0 && (mcqAnswered / mcqs.length) < 0.75) {
                          alert('Please answer at least 75% of MCQs')
                          setFinalizing(false)
                          return
                        }
                        if (mcqs.length === 0) {
                          setMcqSubmitted(true)
                        } else {
                          const answersPayload = Object.entries(mcqSel)
                            .filter(([qid, idx]) => typeof idx === 'number' && !Number.isNaN(idx))
                            .map(([qid, idx]) => ({ question_id: Number(qid), selected_index: idx }))
                          const res = await submitMcq(answersPayload, attemptId)
                          setMcqResult(res)
                          setMcqSubmitted(true)
                        }
                      }

                      // Ensure Scenario section submitted if pending
                      if (!scenarioSubmitted) {
                        const scenAnswered = questions.filter(q => ((answers[q.id] || '').trim().length > 0)).length
                        if (questions.length > 0 && (scenAnswered / questions.length) < 0.75) {
                          alert('Please answer at least 75% of scenario questions')
                          setFinalizing(false)
                          return
                        }
                        if (questions.length === 0) {
                          setScenarioSubmitted(true)
                        } else {
                          const scenPayload = questions.map(q => ({ question_id: q.id, response: answers[q.id] || '' }))
                          const res2 = await submitAnswers(scenPayload, attemptId)
                          setScenarioResult(res2)
                          setScenarioSubmitted(true)
                        }
                      }

                      // Validate lab completion threshold locally
                      const uploadedCount = Object.keys(labUploaded).length
                      const total = labTasks.length || 0
                      if (total > 0 && (uploadedCount / total) < 0.75) {
                        alert('Please submit at least 75% of lab tasks')
                        setFinalizing(false)
                        return
                      }
                      setLabSubmitted(true)
                      try {
                        if (attemptId) {
                          const summary = await getAttemptSummary(attemptId)
                          setFinalResult(summary)
                        }
                      } catch {}
                      setSection('done')
                      setShowReview(false)
                  } catch (e) {
                    console.error('Finalize error', e)
                    alert(`Something went wrong while finalizing submission: ${extractErr(e)}`)
                    } finally {
                      setFinalizing(false)
                    }
                  }}>Submit Exam</button>
                </div>
              </div>
            </div>
          )}

          {section==='done' && (
            <div className="card">
              <h2 className="font-semibold mb-2">Submission complete</h2>
              <p className="text-gray-700">Thanks! Your answers have been submitted. Results are summarized below.</p>
              {(finalResult || mcqResult || scenarioResult) && (
                <div className="mt-3 text-sm">
                  <div className="grid md:grid-cols-3 gap-3">
                    <div className="border rounded p-2">
                      <div className="font-semibold">Scenario</div>
                      {finalResult ? (
                        <>
                          <div>Answered: {finalResult.scenario.answered}/{finalResult.scenario.total}</div>
                          <div>Score: {finalResult.scenario.score} / {finalResult.scenario.max_score}</div>
                        </>
                      ) : (
                        <div>Score: {scenarioResult?.total_score ?? 0} / {scenarioResult?.max_score ?? 0}</div>
                      )}
                    </div>
                    <div className="border rounded p-2">
                      <div className="font-semibold">MCQ</div>
                      {finalResult ? (
                        <>
                          <div>Answered: {finalResult.mcq.answered}/{finalResult.mcq.total}</div>
                          <div>Score: {finalResult.mcq.score} / {finalResult.mcq.max_score}</div>
                        </>
                      ) : (
                        <div>Score: {mcqResult?.total_score ?? 0} / {mcqResult?.max_score ?? 0}</div>
                      )}
                    </div>
                    <div className="border rounded p-2">
                      <div className="font-semibold">Lab</div>
                      {finalResult ? (
                        <>
                          <div>Submitted: {finalResult.lab.answered}/{finalResult.lab.total}</div>
                          <div>Score: {finalResult.lab.score} / {finalResult.lab.max_score}</div>
                        </>
                      ) : (
                        <div>Score: Pending review</div>
                      )}
                    </div>
                  </div>
                  <div className="mt-3 font-semibold">
                    {finalResult ? (
                      <>Final: {finalResult.combined_max > 0 ? Math.round((finalResult.combined_score / finalResult.combined_max) * 10000) / 100 : 0}%</>
                    ) : (
                      (() => {
                        const s = (scenarioResult?.total_score || 0) + (mcqResult?.total_score || 0)
                        const m = (scenarioResult?.max_score || 0) + (mcqResult?.max_score || 0)
                        const pct = m > 0 ? Math.round((s / m) * 10000) / 100 : 0
                        return <>Final (without Lab): {pct}%</>
                      })()
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
