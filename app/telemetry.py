"""
Live telemetry: reads RaceRoom's shared memory and turns it into one
simple Telemetry snapshot the rest of the program understands.
"""
import ctypes as C
import sys
from dataclasses import dataclass, field

from r3e_shared import R3EShared, DriverData, NUM_DRIVERS_MAX, R3E_SHARED_MEMORY_NAME, R3E_VERSION_MAJOR, cstr


def _four(v=0.0):
    return field(default_factory=lambda: [v] * 4)


@dataclass
class Telemetry:
    # state
    t: float = 0.0                # simulation time (s)
    active: bool = False          # player is driving on track, game not paused
    in_garage: bool = False
    in_menus: bool = False
    # event
    track: str = ""
    layout: str = ""
    track_id: int = -1
    layout_id: int = -1
    layout_len: float = 0.0
    car_id: int = -1
    livery_id: int = -1
    car_class_id: int = -1
    car_length: float = 4.5
    session_type: int = -1        # 0 practice, 1 qualify, 2 race, 3 warmup
    session_phase: int = -1       # 5 = green
    session_length_format: int = -1
    number_of_laps: int = -1
    time_remaining: float = -1.0
    # lap
    completed_laps: int = -1
    lap_dist: float = 0.0
    lap_frac: float = 0.0
    lap_valid: bool = True
    lap_time_current: float = -1.0
    lap_time_previous: float = -1.0
    lap_time_best: float = -1.0
    delta_best: float = -1000.0
    position: int = -1
    num_cars: int = 0
    gap_ahead: float = -1.0
    gap_behind: float = -1.0
    # pit
    in_pitlane: bool = False
    pit_window_status: int = -1
    pit_window_start: int = -1
    pit_window_end: int = -1
    pit_state: int = -1
    num_pitstops: int = -1
    # car dynamics
    pos_x: float = 0.0
    pos_z: float = 0.0
    speed: float = 0.0            # m/s
    rpm: float = 0.0
    max_rpm: float = 0.0
    gear: int = 0
    throttle: float = 0.0
    brake: float = 0.0
    steer: float = 0.0            # -1..1
    steer_lock_deg: float = 0.0
    yaw_rate: float = 0.0         # rad/s (signed)
    lat_acc: float = 0.0          # m/s^2 (signed)
    long_acc: float = 0.0
    # fuel
    fuel_left: float = -1.0
    fuel_capacity: float = -1.0
    fuel_per_lap: float = -1.0
    fuel_use_active: int = -1
    tire_wear_active: int = -1
    # tyres / brakes  (index 0 FL, 1 FR, 2 RL, 3 RR)
    tire_wear: list = _four(1.0)
    tire_grip: list = _four(1.0)
    tire_temp: list = field(default_factory=lambda: [[0.0, 0.0, 0.0] for _ in range(4)])
    tire_temp_opt: list = _four(-1.0)
    tire_temp_cold: list = _four(-1.0)
    tire_temp_hot: list = _four(-1.0)
    tire_pressure: list = _four(-1.0)
    tire_speed: list = _four(0.0)
    tire_flatspot: list = _four(0)
    tire_on_track: list = field(default_factory=lambda: [True] * 4)
    brake_temp: list = _four(-1.0)
    brake_temp_opt: list = _four(-1.0)
    brake_temp_cold: list = _four(-1.0)
    brake_temp_hot: list = _four(-1.0)
    brake_bias: float = -1.0
    tc_setting: int = -1
    # damage (0..1, 1 = fine)
    damage_aero: float = 1.0
    damage_engine: float = 1.0
    damage_susp: float = 1.0
    damage_trans: float = 1.0
    # flags / penalties
    flag_yellow: int = 0
    flag_blue: int = 0
    flag_black_white: int = 0
    flag_checkered: int = 0
    num_penalties: int = 0
    pen_drive_through: float = -1.0
    pen_stop_go: float = -1.0
    cut_warnings: int = -1
    finish_status: int = -1       # 1 = finished
    incident_points: int = -1
    best_leader_class: float = -1.0
    others_in_pit: int = 0
    player_name: str = ""
    # cars directly ahead / behind in the standings
    ahead_name: str = ""
    ahead_last: float = -1.0
    ahead_laps: int = -1
    behind_name: str = ""
    behind_last: float = -1.0
    behind_laps: int = -1
    # for the spotter
    vel_x: float = 0.0
    vel_z: float = 0.0
    others: list = field(default_factory=list)   # (x, z) of other cars on track
    my_sectors: list = None       # your last lap, per sector (seconds)
    ahead_sectors: list = None    # car ahead's last lap, per sector
    behind_sectors: list = None
    sector_starts: list = None    # where sectors 2 and 3 start (fraction of the lap)
    spot_x: float = None          # your car in the same list as the others (same coordinates)
    spot_z: float = None


class R3EReader:
    """Reads RaceRoom's shared memory on Windows (read-only, no game files touched)."""

    FILE_MAP_READ = 0x0004

    def __init__(self):
        self.size = C.sizeof(R3EShared)
        self.buf = R3EShared()
        self.handle = None
        self.addr = None
        self.view_size = 0
        self.warned_version = False
        if sys.platform != "win32":
            raise RuntimeError("RaceRoom telemetry is only available on Windows")
        self.k32 = C.WinDLL("kernel32", use_last_error=True)
        self.k32.OpenFileMappingW.restype = C.c_void_p
        self.k32.OpenFileMappingW.argtypes = [C.c_uint32, C.c_int, C.c_wchar_p]
        self.k32.MapViewOfFile.restype = C.c_void_p
        self.k32.MapViewOfFile.argtypes = [C.c_void_p, C.c_uint32, C.c_uint32, C.c_uint32, C.c_size_t]
        self.k32.UnmapViewOfFile.argtypes = [C.c_void_p]
        self.k32.CloseHandle.argtypes = [C.c_void_p]

        class MBI(C.Structure):
            _fields_ = [("BaseAddress", C.c_void_p), ("AllocationBase", C.c_void_p),
                        ("AllocationProtect", C.c_uint32), ("PartitionId", C.c_uint16),
                        ("RegionSize", C.c_size_t), ("State", C.c_uint32),
                        ("Protect", C.c_uint32), ("Type", C.c_uint32)]
        self.MBI = MBI
        self.k32.VirtualQuery.argtypes = [C.c_void_p, C.POINTER(MBI), C.c_size_t]
        self.k32.VirtualQuery.restype = C.c_size_t

    def _open(self):
        h = self.k32.OpenFileMappingW(self.FILE_MAP_READ, 0, R3E_SHARED_MEMORY_NAME)
        if not h:
            return False
        addr = self.k32.MapViewOfFile(h, self.FILE_MAP_READ, 0, 0, 0)
        if not addr:
            self.k32.CloseHandle(h)
            return False
        mbi = self.MBI()
        self.k32.VirtualQuery(addr, C.byref(mbi), C.sizeof(mbi))
        self.handle, self.addr = h, addr
        self.region = int(mbi.RegionSize) or self.size
        self.view_size = min(self.size, self.region)
        return True

    def close(self):
        if self.addr:
            self.k32.UnmapViewOfFile(self.addr)
        if self.handle:
            self.k32.CloseHandle(self.handle)
        self.addr = self.handle = None

    def read(self):
        """Returns a Telemetry, or None if RaceRoom isn't running."""
        if not self.addr and not self._open():
            return None
        C.memmove(C.addressof(self.buf), self.addr, self.view_size)
        s = self.buf
        if s.version_major != R3E_VERSION_MAJOR and not self.warned_version:
            print(f"[warning] RaceRoom shared memory version {s.version_major}.{s.version_minor}, "
                  f"expected {R3E_VERSION_MAJOR}.x - some values may be wrong")
            self.warned_version = True
        return convert(s, self._drivers(s))

    def _drivers(self, s):
        """The other cars, read where the GAME says they are (offset + size per car) - so a
        newer/older RaceRoom with a different record size can't scramble their positions."""
        n = max(0, min(s.num_cars, NUM_DRIVERS_MAX))
        off, size = s.all_drivers_offset, s.driver_data_size
        ours_off, ours_size = R3EShared.all_drivers_data_1.offset, C.sizeof(DriverData)
        if off <= 0 or size <= 0 or (off == ours_off and size == ours_size):
            return None                                    # our layout matches: use it as is
        if not getattr(self, "warned_layout", False):
            print(f"[telemetry] car list at {off} x {size} bytes (expected {ours_off} x {ours_size}) - adapting")
            self.warned_layout = True
        out = []
        for i in range(n):
            start = off + i * size
            if start + min(size, ours_size) > self.region:
                break
            d = DriverData()
            C.memmove(C.addressof(d), self.addr + start, min(size, ours_size))
            out.append(d)
        return out


def convert(s, drivers=None):
    t = Telemetry()
    p = s.player
    t.t = p.game_simulation_time
    t.in_garage = s.game_player_in_garage == 1
    t.in_menus = s.game_in_menus == 1
    t.active = (s.game_paused != 1 and s.game_in_menus != 1 and s.game_in_replay != 1
                and s.control_type == 0 and not t.in_garage and s.lap_distance >= 0)
    t.track = cstr(s.track_name)
    t.layout = cstr(s.layout_name)
    t.track_id, t.layout_id = s.track_id, s.layout_id
    t.layout_len = s.layout_length
    t.car_id = s.vehicle_info.model_id
    t.livery_id = s.vehicle_info.livery_id
    t.car_class_id = s.vehicle_info.class_id
    t.car_length = s.vehicle_info.car_length if s.vehicle_info.car_length > 1 else 4.5
    t.session_type, t.session_phase = s.session_type, s.session_phase
    t.session_length_format = s.session_length_format
    t.number_of_laps = s.number_of_laps
    t.time_remaining = s.session_time_remaining
    t.completed_laps = s.completed_laps
    t.lap_dist, t.lap_frac = s.lap_distance, s.lap_distance_fraction
    t.lap_valid = s.current_lap_valid != 0      # 1 valid, 0 invalid, -1 = game doesn't say
    t.lap_time_current = s.lap_time_current_self
    t.lap_time_previous = s.lap_time_previous_self
    t.lap_time_best = s.lap_time_best_self
    t.delta_best = s.time_delta_best_self
    t.position, t.num_cars = s.position, s.num_cars
    t.gap_ahead, t.gap_behind = s.time_delta_front, s.time_delta_behind
    t.in_pitlane = s.in_pitlane == 1
    t.pit_window_status = s.pit_window_status
    t.pit_window_start, t.pit_window_end = s.pit_window_start, s.pit_window_end
    t.pit_state, t.num_pitstops = s.pit_state, s.num_pitstops
    t.pos_x, t.pos_z = p.position.x, p.position.z
    t.speed = s.car_speed
    t.rpm = s.engine_rps * 9.5493
    t.max_rpm = s.max_engine_rps * 9.5493
    t.gear = s.gear
    t.throttle = max(0.0, s.throttle)
    t.brake = max(0.0, s.brake)
    t.steer = s.steer_input_raw
    t.steer_lock_deg = s.steer_lock_degrees
    t.yaw_rate = p.local_angular_velocity.y
    t.lat_acc = p.local_acceleration.x
    t.long_acc = p.local_acceleration.z
    t.fuel_left, t.fuel_capacity, t.fuel_per_lap = s.fuel_left, s.fuel_capacity, s.fuel_per_lap
    t.fuel_use_active, t.tire_wear_active = s.fuel_use_active, s.tire_wear_active
    t.tire_wear = list(s.tire_wear)
    t.tire_grip = list(s.tire_grip)
    t.tire_temp = [list(s.tire_temp[i].current_temp) for i in range(4)]
    t.tire_temp_opt = [s.tire_temp[i].optimal_temp for i in range(4)]
    t.tire_temp_cold = [s.tire_temp[i].cold_temp for i in range(4)]
    t.tire_temp_hot = [s.tire_temp[i].hot_temp for i in range(4)]
    t.tire_pressure = list(s.tire_pressure)
    t.tire_speed = list(s.tire_speed)
    t.tire_flatspot = list(s.tire_flatspot)
    t.tire_on_track = [m not in (2, 3, 4) for m in s.tire_on_mtrl]  # grass, dirt, gravel = off
    t.brake_temp = [s.brake_temp[i].current_temp for i in range(4)]
    t.brake_temp_opt = [s.brake_temp[i].optimal_temp for i in range(4)]
    t.brake_temp_cold = [s.brake_temp[i].cold_temp for i in range(4)]
    t.brake_temp_hot = [s.brake_temp[i].hot_temp for i in range(4)]
    t.brake_bias = s.brake_bias
    t.tc_setting = s.traction_control_setting
    d = s.car_damage
    t.damage_aero, t.damage_engine = d.aerodynamics, d.engine
    t.damage_susp, t.damage_trans = d.suspension, d.transmission
    t.flag_yellow = s.flags.yellow
    t.flag_blue = s.flags.blue
    t.flag_black_white = s.flags.black_and_white
    t.flag_checkered = s.flags.checkered
    t.num_penalties = s.num_penalties
    t.pen_drive_through = s.penalties.drive_through
    t.pen_stop_go = s.penalties.stop_and_go
    t.cut_warnings = s.cut_track_warnings
    t.finish_status = s.finish_status
    t.player_name = cstr(s.player_name)
    t.incident_points = s.incident_points
    t.best_leader_class = s.lap_time_best_leader_class
    if drivers is None:
        n = max(0, min(s.num_cars, len(s.all_drivers_data_1)))
        drivers = [s.all_drivers_data_1[i] for i in range(n)]
    n = len(drivers)
    me = s.vehicle_info.slot_id
    t.vel_x, t.vel_z = p.velocity.x, p.velocity.z
    others = []
    mine = None
    for dd in drivers:                         # find yourself: by slot, else by your place
        if me >= 0 and dd.driver_info.slot_id == me:
            mine = dd
            break
    if mine is None and s.position > 0:
        mine = next((dd for dd in drivers if dd.place == s.position), None)
    for dd in drivers:
        if dd is not mine and dd.in_pitlane != 1:
            others.append((dd.position.x, dd.position.z))
    if mine is not None and (mine.position.x or mine.position.z):
        t.spot_x, t.spot_z = mine.position.x, mine.position.z
    t.others = others
    # RaceRoom gives sector times as splits (time at the end of each sector) - check against
    # your own last lap, so the maths is right either way
    mine_prev = list(s.sector_time_previous_self)
    cumulative = s.lap_time_previous_self > 0 and mine_prev[2] > 0 and abs(mine_prev[2] - s.lap_time_previous_self) < 0.05
    t.my_sectors = _sectors(mine_prev, cumulative)
    ss = s.sector_start_factors
    if 0 < ss.sector2 < ss.sector3 < 1:
        t.sector_starts = [ss.sector2, ss.sector3]
    for i in range(n):
        dd = drivers[i]
        if s.position <= 0 or dd.place not in (s.position - 1, s.position + 1):
            continue
        secs = _sectors(list(dd.sector_time_previous_self), cumulative)
        last = sum(secs) if secs else -1.0
        name = cstr(dd.driver_info.name)
        if dd.place == s.position - 1:
            t.ahead_name, t.ahead_last, t.ahead_laps = name, last, dd.completed_laps
            t.ahead_sectors = secs
        else:
            t.behind_name, t.behind_last, t.behind_laps = name, last, dd.completed_laps
            t.behind_sectors = secs
    t.others_in_pit = sum(1 for dd in drivers if dd.in_pitlane == 1 and dd is not mine)
    return t


def _sectors(raw, cumulative):
    """[s1, s2, s3] in seconds per sector, or None if the lap isn't complete."""
    if len(raw) != 3 or not all(x > 0 for x in raw):
        return None
    if cumulative:
        out = [raw[0], raw[1] - raw[0], raw[2] - raw[1]]
        return out if all(x > 0 for x in out) else None
    return list(raw)
