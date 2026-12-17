from config import SESSION_KEY, START
from src.historical.interval import IntervalData
from src.historical.lap import LapData
from src.historical.overtake import OvertakeData
from src.historical.pit import PitData
from src.historical.position import PositionData
from src.historical.race_control import RaceControlData
from src.historical.stint import StintData
from src.simulation.live_simulation import HistoricalPayload, LiveSimulation
from src.simulation.mqtt_client import MqttClient

SPEED = 2

if __name__ == "__main__":
    interval = IntervalData(SESSION_KEY).construct_intervals_from_api()
    lap = LapData(SESSION_KEY).construct_laps_from_api()
    position = PositionData(SESSION_KEY).construct_positions_from_api()
    overtake = OvertakeData(SESSION_KEY).construct_overtakes_from_api()
    pit = PitData(SESSION_KEY).construct_pits_from_api()
    stint = StintData(SESSION_KEY).construct_stints_from_api()
    race_control = RaceControlData(SESSION_KEY).construct_race_controls_from_api()
    payload = HistoricalPayload(interval, lap, position, overtake, pit, stint, race_control)
    mqtt = MqttClient()
    simulator = LiveSimulation(payload, mqtt)
    simulator.run(START, SPEED)
