import {expect,test} from 'vitest'
import {isSmsPhone,normalizeSmsPhone} from '../src/lib/api'
test('建档手机号去掉空格及国际前缀',()=>{
 const phone=normalizeSmsPhone('+86 １３８ 0000-0000')
 expect(phone).toBe('13800000000')
 expect(isSmsPhone(phone)).toBe(true)
 expect(isSmsPhone('1380000000')).toBe(false)
})
