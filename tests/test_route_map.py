"""The flow board's route map counts open orders by plant and stage and the moves ahead of them."""

import json
import sqlite3


def test_route_map_counts_orders_by_plant_and_pending_transfers(client):
    assert client.post('/api/seed', params={'profile': 'compact'}).status_code == 200
    board = client.get('/api/flow-board').json()
    route_map = board['route_map']
    assert route_map['plants'] == ['Plant-A', 'Plant-B']
    assert route_map['stages'] == [queue['stage'] for queue in board['queues']]
    # Every open order with a plant is in exactly one cell, so the cells add up to the WIP total.
    assert sum(cell['orders'] for cell in route_map['cells']) + route_map['unassigned_orders'] == board['total_wip_orders']
    for queue in board['queues']:
        assert sum(cell['orders'] for cell in route_map['cells'] if cell['stage'] == queue['stage']) == queue['queue_depth']
    # The compact profile has one order that moves to Plant-B for CNC Machining.
    assert route_map['transfers'] == [
        {'origin': 'Plant-A', 'destination': 'Plant-B', 'stage': 'CNC Machining', 'orders': 1},
    ]

    with sqlite3.connect(client.app.state.database_path) as db:
        order_id, = db.execute("SELECT id FROM work_orders WHERE stage_transfers IS NOT NULL").fetchone()
        # Once the order is at its destination stage, the move is no longer ahead of it.
        db.execute("UPDATE work_orders SET current_stage = 'CNC Machining', plant = 'Plant-B', "
                   "stage_transfers = ? WHERE id = ?", (json.dumps({}), order_id))
        db.execute("UPDATE work_orders SET plant = NULL WHERE id = (SELECT MIN(id) FROM work_orders "
                   "WHERE status = 'QUEUED' AND id != ?)", (order_id,))
    route_map = client.get('/api/flow-board').json()['route_map']
    assert route_map['transfers'] == [] and route_map['unassigned_orders'] == 1
    assert client.post('/api/seed').status_code == 200
