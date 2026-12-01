"""Вымышленный салон «Лотос»: услуги, мастера и рабочие часы."""
from datetime import time

from .core import Master, Salon, Service

SERVICES = [
    Service(1, "Стрижка", 60, 1800),
    Service(2, "Маникюр", 90, 2200),
    Service(3, "Окрашивание", 150, 5500),
]

MASTERS = [
    Master(1, "Анна", (1, 3), {d: (time(10), time(20)) for d in range(0, 6)}, ((time(14), time(15)),)),
    Master(2, "Мария", (2,), {d: (time(11), time(19)) for d in range(1, 7)}, ((time(15), time(15, 30)),)),
    Master(3, "Ирина", (1, 2), {d: (time(9), time(18)) for d in range(0, 5)}, ((time(13), time(14)),)),
]


def make_salon(db_path, clock, **kw) -> Salon:
    return Salon(db_path, SERVICES, MASTERS, clock=clock, **kw)
