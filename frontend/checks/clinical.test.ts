import {expect,test} from 'vitest'
import {clinicalLabel,ROLE_LABELS} from '../../shared/clinicalDict'
test('临床编码与角色使用中文',()=>{
  expect(clinicalLabel('PLAN_CLINICAL')).toBe('临床诊疗方案')
  expect(ROLE_LABELS.DOCTOR).toBe('主治医生')
})
