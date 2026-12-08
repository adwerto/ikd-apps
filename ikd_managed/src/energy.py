"""Conservative, read-only balance of PV/grid/battery. Never controls the inverter."""
from engine import number,age,dt
IDS={'pv':'sensor.inverter_pv_power','load':'sensor.inverter_load_power','grid':'sensor.inverter_grid_power','battery':'sensor.inverter_battery_power','soc':'sensor.inverter_battery'}

def energy_quality(states,now,prefs=None,signs_verified=False):
    prefs=prefs or {'pv_start':'09:00','pv_end':'12:00'};values={};times={};reasons=[]
    for key,eid in IDS.items():
        state=states.get(eid,{})
        value=number(state.get('state'));unit=state.get('attributes',{}).get('unit_of_measurement')
        if key=='soc':
            if unit!='%' or value is None or not 0<=value<=100:reasons.append('Brak poprawnego SOC');value=None
        else:
            if unit=='kW' and value is not None:value*=1000
            elif unit!='W':reasons.append('Nieznana jednostka '+key);value=None
            if value is None:reasons.append('Brak mocy '+key)
            elif key in ['pv','load'] and value<0:reasons.append('Ujemna moc '+key)
        values[key]=value
        if age(state,now)>1800 or age(state,now)<0:reasons.append('Nieaktualne dane '+key)
        try:times[key]=dt(state.get('last_reported') or state['last_updated']).timestamp()
        except (KeyError,ValueError,TypeError):reasons.append('Brak czasu '+key)
    power_times=[times[k] for k in ['pv','load','grid','battery'] if k in times]
    skew=max(power_times)-min(power_times) if len(power_times)==4 else None
    # Profile reads the power group every 5s. Permit 3 poll cycles, not mixed minutes.
    if skew is None or skew>15:reasons.append('Niespójne czasy mocy')
    if not signs_verified:reasons.append('Niepotwierdzone znaki mocy sieci lub baterii')
    pv,load,grid,battery=(values[k] for k in ['pv','load','grid','battery'])
    residual=None
    if all(v is not None for v in [pv,load,grid,battery]) and signs_verified:
        # Confirmed Deye convention: grid>0 imports; battery>0 discharges.
        residual=pv+grid+battery-load
        tolerance=max(100,.15*max(pv,load,abs(battery),1))
        if abs(residual)>tolerance:reasons.append('Bilans mocy niespójny (straty lub różne chwile pomiarów)')
    fresh=not any(r.startswith(('Brak','Nieaktualne','Nieznana','Ujemna','Niespójne')) for r in reasons)
    valid=not reasons
    export=max(0,-grid) if grid is not None and signs_verified else None
    imported=max(0,grid) if grid is not None and signs_verified else None
    charging=max(0,-battery) if battery is not None and signs_verified else None
    discharging=max(0,battery) if battery is not None and signs_verified else None
    # Ignore meter noise <=50 W; any stronger battery discharge disqualifies solar surplus.
    surplus=min(max(0,pv-load-max(0,-battery)),max(0,-grid)) if valid and battery<=50 else 0
    surplus=surplus if surplus>50 else 0
    if not valid:label='Brak wiarygodnego potwierdzenia nadwyżki'
    elif discharging>50:label='Magazyn oddaje energię; brak potwierdzonej nadwyżki PV'
    elif surplus>0:label='Potwierdzona nadwyżka PV'
    elif imported>50:label='Import z sieci; brak nadwyżki PV'
    else:label='Brak potwierdzonej nadwyżki PV'
    preferred=f"{prefs['pv_start']}–{prefs['pv_end']} przy rzeczywistej nadwyżce; komfort ma pierwszeństwo"
    if valid and values['soc']<30:preferred='Mała rezerwa baterii; komfort ma pierwszeństwo'
    return dict(pv_W=pv,load_W=load,grid_W=grid,battery_W=battery,soc_percent=values['soc'],import_W=imported,export_W=export,battery_charge_W=charging,battery_discharge_W=discharging,surplus_W=round(surplus),data_fresh=fresh,balance_verified=valid,quality='ok' if valid else 'uncertain',reasons=list(dict.fromkeys(reasons)),power_time_skew_seconds=round(skew,2) if skew is not None else None,balance_residual_W=round(residual,1) if residual is not None else None,flow_label=label,grid_sign='positive_import' if signs_verified else 'unverified',battery_sign='positive_discharge' if signs_verified else 'unverified',forecast='Brak zweryfikowanej ilościowej prognozy PV',preferred_time=preferred)
