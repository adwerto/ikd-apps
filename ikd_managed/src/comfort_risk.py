"""Evening risk is a separate heuristic assessment, never an actuator or precise forecast."""
from engine import dt,iso

def evaluate(assessment,now,mode=None):
 room=assessment['observations']['room'];trend=assessment['observations']['trends'];weather=assessment['observations']['weather'];window=assessment['evening_risk'];start=dt(window['target_start']);end=dt(window['target_end']);hours=max(0,(start-now).total_seconds()/3600);temp=room.get('value_C');current=assessment['comfort']['state'];factors=[]
 low,high=assessment['observations'].get('comfort_band_C',[22.2,22.8])
 level='insufficient_data'
 if room.get('usable') and trend.get('quality')=='available' and weather.get('quality')=='available':
  direction=trend.get('direction');cold=weather.get('cold_next24h') or weather.get('cooling_next18h')
  if temp>high or assessment['comfort'].get('upper_limit_risk'):level='overheating';factors.append('Temperatura przy górnej granicy komfortu lub powyżej niej.')
  elif start<=now<end and temp<low:level='high';factors.append('Okno komfortu już trwa i temperatura jest poniżej pasma; to obserwacja, nie prognoza.')
  elif temp<low and direction=='falling':level='high';factors.append('Temperatura poniżej pasma i spadkowy trend przed wieczorem.')
  elif temp<low:level='elevated';factors.append('Obecne niedogrzanie nie dowodzi późniejszej temperatury; obserwuj odbudowę i czas do wieczora.')
  elif direction=='falling' and cold and hours<=8:level='elevated';factors.append('Malejąca temperatura, chłodna prognoza i zbliżające się okno komfortu.')
  else:level='low';factors.append('Reguły nie wskazują teraz podwyższonego ryzyka wychłodzenia; nie jest to gwarancja.')
  if mode and mode.get('confidence')=='confirmed' and mode.get('mode')=='co':factors.append('Potwierdzono pracę obiegu CO; brak kalibracji nie pozwala wyliczyć późniejszej temperatury.')
 else:factors.append('Do oceny przyszłego komfortu brakuje potwierdzonego salonu, trendu lub prognozy; aktualną ocenę pokazano osobno.')
 return dict(level=level,label={'overheating':'Ryzyko przekroczenia górnej granicy','low':'Niskie ryzyko wychłodzenia','elevated':'Podwyższone ryzyko','high':'Wysokie ryzyko','insufficient_data':'Brak wystarczających danych'}[level],current_comfort_state=current,target_start=iso(start),target_end=iso(end),hours_to_window=round(hours,2),factors=factors,temperature_prediction_C=None,probability_percent=None,method='separate uncalibrated heuristic; current deficit is not a numerical future forecast')
