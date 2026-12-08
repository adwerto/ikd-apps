"""Temperature evidence from a verified raw Tuya DP; MQTT arrival is not sample time."""
from datetime import datetime,timezone
from engine import number,dt,iso
import os
IEEE=os.environ.get('IKD_THERMOSTAT_IEEE','')
# Preserve the previous maximum age; do not solve missing reports by widening it.
MAX_REPORT_AGE=10800

class TemperatureQuality:
    def __init__(self,saved=None):
        self.saved=dict(saved) if isinstance(saved,dict) else {};self.last_rejection=None
        try:
            if self.saved.get('last_report_at') and dt(self.saved['last_report_at']).tzinfo is None:raise ValueError('Missing timezone')
        except (ValueError,TypeError,AttributeError):self.saved={}
    def ingest(self,payload,now,retained=False):
        if not isinstance(payload,dict) or payload.get('schema')!=1 or payload.get('ieee')!=IEEE:return False
        if payload.get('kind')=='device_contact':
            try:t=dt(payload['contact_at'])
            except (KeyError,ValueError,TypeError,AttributeError):return False
            if not 0<=(now-t).total_seconds()<=86400:return False
            if self.saved.get('last_contact_at') and t<=dt(self.saved['last_contact_at']):return False
            self.saved['last_contact_at']=iso(t);return True
        if payload.get('kind')!='temperature_report' or payload.get('provenance')!='zigbee_tuya_dp16' or payload.get('raw_dp')!=16 or payload.get('raw_type')!=2:return False
        value=number(payload.get('temperature_C'))
        if isinstance(payload.get('temperature_C'),bool) or value is None or not -10<=value<=50:return False
        try:stamp=dt(payload['reported_at']);seconds=(now-stamp).total_seconds()
        except (KeyError,ValueError,TypeError,AttributeError):return False
        if seconds<0 or seconds>30*86400:return False
        previous=self.saved.get('last_report_at');old=number(self.saved.get('value_C'))
        if previous and stamp<=dt(previous):return False
        if old is not None and previous and abs(value-old)>2 and (stamp-dt(previous)).total_seconds()<600:
            suspect=self.saved.get('quarantine',{})
            if suspect.get('value_C')!=value or (stamp-dt(suspect['at'])).total_seconds()<60:
                self.saved['quarantine']={'value_C':value,'at':iso(stamp)};self.last_rejection='Niepotwierdzony skok temperatury';return True
        self.saved.pop('quarantine',None);self.last_rejection=None
        changed=old is not None and old!=value
        if changed:self.saved['last_value_change_at']=iso(stamp)
        elif old is None:self.saved['first_observed_at']=iso(stamp)
        self.saved.update(value_C=value,last_report_at=iso(stamp),last_contact_at=iso(stamp),same_value_confirmed=old is not None and not changed,provenance='zigbee_tuya_dp16',session=payload.get('session'),sequence=payload.get('sequence'),report_count=payload.get('report_count'),last_delivery_retained=bool(retained))
        return True
    def evaluate(self,ha,now,bridge_online=None):
        value=number(ha.get('state'));available=value is not None and ha.get('state') not in ['unknown','unavailable']
        proof=self.saved.get('last_report_at');age=(now-dt(proof)).total_seconds() if proof else None
        result=dict(value_C=value,last_value_change_at=self.saved.get('last_value_change_at'),ha_last_changed=ha.get('last_changed'),ha_last_updated=ha.get('last_updated'),ha_last_reported=ha.get('last_reported'),last_confirmed_report_at=proof,last_contact_at=self.saved.get('last_contact_at'),report_age_seconds=round(age,1) if age is not None else None,provenance=self.saved.get('provenance'),threshold_seconds=MAX_REPORT_AGE,usable_for_recommendation=False)
        if not available or bridge_online is False:status='unavailable';reason='Źródło temperatury lub Zigbee2MQTT niedostępne'
        elif self.saved.get('quarantine'):status='uncertain';reason='Niepotwierdzony skok temperatury; wymagane kolejne zgodne raporty'
        elif bridge_online is None:status='uncertain';reason='Brak aktualnego potwierdzenia stanu Zigbee2MQTT'
        elif not proof:status='uncertain';reason='Brak potwierdzonego surowego raportu temperatury; znaczniki HA i last_seen nie wystarczają'
        elif age<0 or age>MAX_REPORT_AGE:status='stale';reason='Brak potwierdzonego raportu temperatury w dopuszczalnym czasie'
        elif abs(value-self.saved['value_C'])>.25:status='uncertain';reason='Rozbieżność HA i ostatniego surowego raportu termostatu'
        else:
            status='stable_confirmed' if self.saved.get('same_value_confirmed') else 'fresh';reason='Potwierdzony raport DP16, także dla niezmienionej wartości';result['usable_for_recommendation']=True
        result.update(status=status,reason=reason);return result
