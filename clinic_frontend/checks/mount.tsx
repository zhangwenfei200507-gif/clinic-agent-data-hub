import * as react from 'react'
import * as dom from 'react-dom/client'
import {DentalTwinStudio} from '@dental/DentalTwinStudio'
export function mount(){
    const root=dom.createRoot(document.body.appendChild(document.createElement('section')))
    window.draw=(patient,version)=>root.render(react.createElement(DentalTwinStudio,{
      mode:'doctor_review',theme:'light',onReleaseToPatient:async()=>{},
      twinData:{patient_uuid:patient,teeth:[{fdi:'36',condition:'MISSING',timeline:[]}],risk_alerts:{clinical_alerts:[],allergies:[]},
        latest_snapshot:{snapshot_id:version,scan_modality_label:'数字化影像',status_label:'待签发'},linked_images:[],snapshots:[]}
    }))
    window.draw('demo1','v1')
}
