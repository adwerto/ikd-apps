def reference_archive(self,filters):
        technical={'sample','forecast','schedule','request','startup','technical_start','source_quality','worker_restart','continuity_methodology','hourly_history','pump_snapshot','pump_offline','pump_recovered','heartbeat','shutdown'}
        want_technical=filters.get('scope')=='technical'
        entries=[e for e in self.store.latest().values() if (e.get('kind') in technical)==want_technical];entries.sort(key=lambda e:e['time'],reverse=True)
        for field in ['category','status']:
            if filters.get(field):entries=[e for e in entries if e[field]==filters[field]]
        if filters.get('from'):entries=[e for e in entries if dt(e['time']).astimezone(ZoneInfo('Europe/Warsaw')).date().isoformat()>=filters['from']]
        if filters.get('to'):entries=[e for e in entries if dt(e['time']).astimezone(ZoneInfo('Europe/Warsaw')).date().isoformat()<=filters['to']]
        total=len(entries);offset=max(0,int(filters.get('offset',0)));limit=min(100,max(1,int(filters.get('limit',25))))
        page=entries[offset:offset+limit]
        for e in page:e['events']=[x for x in self.store.all() if x['entry_id']==e['entry_id']]
        return dict(rows=page,total=total,offset=offset,limit=limit)