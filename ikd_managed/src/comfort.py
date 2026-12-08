"""Current user-approved comfort band. Historical assessments retain their own bounds."""
LOW_C = 22.0
HIGH_C = 22.5

def band_deviation(value):
    if value is None:
        return None
    return round(value - min(HIGH_C, max(LOW_C, value)), 2)
