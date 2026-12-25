import { describe, expect, it } from 'vitest'
import { ApiError, decodeMcpReply } from '../src/lib/api'

describe('decodeMcpReply 前端统一回执校验', () => {
  const baseExpected = {
    requestId: 'req-1',
    method: 'tools/call' as const,
    target: 'search_grounded_medical_sop',
    traceId: 'req-1',
    requireProjectTrace: true,
  }

  const validReply = {
    jsonrpc: '2.0',
    id: 'req-1',
    result: {
      resultType: 'complete',
      isError: false,
      structuredContent: {
        tool_name: 'search_grounded_medical_sop',
        trace_id: 'req-1',
        status: 'success',
      },
    },
  }

  it('合法完整回执与缺省 resultType 均通过', () => {
    expect(decodeMcpReply(validReply, baseExpected).resultType).toBe('complete')
    const omittedRt = {
      jsonrpc: '2.0',
      id: 'req-1',
      result: {
        isError: false,
        structuredContent: validReply.result.structuredContent,
      },
    }
    expect(decodeMcpReply(omittedRt, baseExpected).resultType).toBe('complete')
  })

  it('错 id、bool id、错 trace、错工具名、result/error 冲突与未知 resultType 全部拒绝', () => {
    const cases: unknown[] = [
      { ...validReply, id: 'wrong-id' },
      { ...validReply, id: true },
      { ...validReply, error: { code: -32603, message: 'conflict' } },
      { jsonrpc: '2.0', id: 'req-1' },
      { ...validReply, result: { ...validReply.result, resultType: 'bad' } },
      { ...validReply, result: { ...validReply.result, resultType: 'input_required' } },
      {
        ...validReply,
        result: {
          ...validReply.result,
          structuredContent: { ...validReply.result.structuredContent, trace_id: 'wrong-trace' },
        },
      },
      {
        ...validReply,
        result: {
          ...validReply.result,
          structuredContent: { ...validReply.result.structuredContent, tool_name: 'other_tool' },
        },
      },
    ]
    for (const c of cases) {
      expect(() => decodeMcpReply(c, baseExpected)).toThrow(ApiError)
    }
  })
})
