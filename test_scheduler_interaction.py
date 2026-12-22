"""Exercise the real calendar UI against synthetic data, with no external writes."""
import copy
from pathlib import Path
import unittest
from urllib.parse import urlparse

from playwright.async_api import async_playwright


class SchedulerInteractionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.driver = await async_playwright().start()
        self.browser = await self.driver.chromium.launch()
        self.page = await self.browser.new_page(viewport={"width": 1366, "height": 768},
                                                timezone_id="Europe/Bucharest")
        self.posts, self.errors = [], []
        self.reject_write = False
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        techs = [dict(id=i, name=f'Mecanic {i}', active=1, department='mecanica',
                      color=color, skills={}) for i, color in [(1,'#5581bf'),(2,'#b17191'),(3,'#58a580')]]
        def job(i, start, end, **extra):
            return dict(id=i, technician_id=1, registration=f'B{i:03}TST',
                        job_number=f'APP-{i}', vehicle='Autoturism test',
                        operations='Verificare sistem răcire și înlocuire termostat',
                        start_at=f'2026-12-22T{start}', end_at=f'2026-12-22T{end}',
                        status='programat', department='mecanica', **extra)
        self.data = dict(week_start='2026-12-21', technicians=techs,
                         appointments=[job(1,'08:30','10:00'),job(2,'08:30','09:00'),
                                       job(3,'09:00','10:30'),job(4,'09:30','10:00'),
                                       job(5,'10:30','10:45'),job(6,'10:45','11:00'),
                                       {**job(7,'11:00','11:30'),'status':'finalizat'}],
                         accepted_requests=[],pending_notifications=[],mechanic_reports=[],
                         skill_labels={},department_labels={'mecanica':'Mecanică'})
        async def route(request):
            path = urlparse(request.request.url).path
            if request.request.method == 'POST':
                self.posts.append((path,request.request.post_data_json))
                if self.reject_write:
                    await request.fulfill(status=409,json={'detail':'Interval ocupat; programarea a fost păstrată.'})
                    return
                ident = int(path.rsplit('/',1)[1])
                row = next(r for r in self.data['appointments'] if r['id']==ident)
                row.update(request.request.post_data_json)
                await request.fulfill(json=row)
            elif path == '/api/scheduler/data':
                await request.fulfill(json=self.data)
            elif path.startswith('/static/') and Path('.'+path).is_file():
                await request.fulfill(body=Path('.'+path).read_text(encoding='utf-8'),
                                      content_type='application/javascript')
            elif path == '/programator':
                await request.fulfill(body=Path('static/scheduler.html').read_text(encoding='utf-8'),
                                      content_type='text/html')
            else:
                await request.fulfill(json={})
        await self.page.route('**/*',route)
        await self.page.goto('https://scheduler.test/programator?recheck_date=2026-12-22')
        await self.page.wait_for_selector('.appointment[data-id="1"]')
        await self.page.evaluate('schedulerLive.stop()')

    async def asyncTearDown(self):
        await self.browser.close()
        await self.driver.stop()
        self.assertEqual(self.errors,[])

    async def box(self, ident):
        return await self.page.locator(f'.appointment[data-id="{ident}"]').bounding_box()

    async def test_simultaneous_and_quarter_hour_jobs_never_cover_each_other(self):
        boxes = [await self.box(i) for i in range(1,8)]
        for i,a in enumerate(boxes):
            self.assertGreater(a['width'],40)
            for b in boxes[i+1:]:
                width=min(a['x']+a['width'],b['x']+b['width'])-max(a['x'],b['x'])
                height=min(a['y']+a['height'],b['y']+b['height'])-max(a['y'],b['y'])
                self.assertFalse(width>0.1 and height>0.1, (a,b))
        self.assertAlmostEqual(boxes[4]['width'],boxes[0]['width'])
        self.assertAlmostEqual(boxes[0]['x'],boxes[1]['x'])
        self.assertGreaterEqual(boxes[1]['y'],boxes[0]['y']+boxes[0]['height'])
        await self.page.set_viewport_size({'width':1024,'height':768})
        self.assertGreater((await self.box(1))['width'],40)

    async def test_mechanic_columns_stay_equal_and_do_not_widen_for_overlaps(self):
        self.data['technicians'] += [dict(id=i,name=f'Mecanic {i}',active=1,
                                         department='mecanica',color='#5581bf',skills={})
                                      for i in range(4,9)]
        await self.page.evaluate('loadData()')
        columns=self.page.locator('.resource-col')
        before=await columns.evaluate_all('(els)=>els.map(e=>e.getBoundingClientRect().width)')
        self.assertEqual(len(before),8)
        self.assertLess(max(before)-min(before),1)
        self.assertLessEqual(max(before),171)
        self.assertGreater((await self.box(1))['width'],40)
        scroll_before=await self.page.locator('.grid-scroll').evaluate('(e)=>e.scrollWidth')
        self.data['appointments']=[self.data['appointments'][0]]
        await self.page.evaluate('loadData()')
        after=await columns.evaluate_all('(els)=>els.map(e=>e.getBoundingClientRect().width)')
        self.assertEqual(before,after)
        self.assertEqual(await self.page.locator('.grid-scroll').evaluate('(e)=>e.scrollWidth'),scroll_before)

    async def test_real_conflicts_warn_without_changing_times_and_local_work_is_labeled(self):
        before=copy.deepcopy(self.data['appointments'])
        self.data['appointments'][0].update(source='albatros_safe_local',continued_from_id=99)
        await self.page.evaluate('loadData()')
        self.assertIn('4 lucrări',await self.page.inner_text('#scheduleConflicts'))
        self.assertEqual(await self.page.locator('.appointment.has-time-conflict').count(),4)
        self.assertIn('Continuare locală',await self.page.locator('.appointment[data-id="1"]').inner_text())
        self.assertIn('08:30–10:00',await self.page.locator('.appointment[data-id="1"] .appointment-time').inner_text())
        self.assertFalse(await self.page.locator('.appointment[data-id="5"]').evaluate("e=>e.classList.contains('has-time-conflict')"))
        self.assertEqual([(r['start_at'],r['end_at']) for r in self.data['appointments']],
                         [(r['start_at'],r['end_at']) for r in before])
        self.assertEqual(self.posts,[])

    async def test_empty_day_has_no_conflict_warning_and_keeps_slot_selection(self):
        self.data['appointments']=[]
        await self.page.evaluate('loadData()')
        self.assertFalse(await self.page.locator('#scheduleConflicts').is_visible())
        self.assertEqual(await self.page.locator('.appointment').count(),0)
        self.assertGreaterEqual(await self.page.locator('#scheduleGrid').evaluate('e=>e.offsetHeight'),260)

    async def test_large_time_gaps_do_not_create_empty_space_between_cards(self):
        self.data['appointments']=[self.data['appointments'][0],
                                  {**self.data['appointments'][1], 'start_at':'2026-12-22T16:00',
                                   'end_at':'2026-12-22T17:00'}]
        await self.page.evaluate('loadData()')
        first,second=await self.box(1),await self.box(2)
        gap=second['y']-first['y']-first['height']
        self.assertGreaterEqual(gap,4)
        self.assertLessEqual(gap,8)
        self.assertAlmostEqual(first['x'],second['x'])
        self.assertIn('16:00–17:00',await self.page.locator('.appointment[data-id="2"]').inner_text())
        self.assertEqual(await self.page.locator('.time-col,.calendar-time-band').count(),0)
        self.assertEqual(self.posts,[])

    async def test_blank_click_suggests_a_free_interval_instead_of_position_time(self):
        await self.page.evaluate('data.appointments=data.appointments.slice(0,1);renderGrid()')
        col=await self.page.locator('.resource-col[data-tech-id="1"]').bounding_box()
        await self.page.mouse.click(col['x']+25,col['y']+150)
        self.assertEqual(await self.page.input_value('#appointmentStart'),'10:00')
        self.assertEqual(self.posts,[])

    async def test_click_opens_only_that_job_without_starting_a_move_or_write(self):
        for ident in (1,2,3,4,5):
            await self.page.locator(f'.appointment[data-id="{ident}"]').scroll_into_view_if_needed()
            rect=await self.box(ident)
            await self.page.mouse.move(rect['x']+25,rect['y']+6)
            await self.page.mouse.down()
            self.assertEqual(await self.page.locator('.moving,.drop-target,.appointment-drag-ghost,.selection-block').count(),0)
            await self.page.mouse.up()
            self.assertEqual(await self.page.input_value('#appointmentId'),str(ident))
            self.assertTrue(await self.page.locator('#appointmentModal').is_visible())
            await self.page.evaluate('closeAppointment()')
        self.assertEqual(self.posts,[])

    async def test_drag_moves_only_selected_job_and_escape_cancels(self):
        before=copy.deepcopy(self.data['appointments'])
        rect=await self.box(2)
        destination=await self.page.locator('.resource-col[data-tech-id="2"]').bounding_box()
        await self.page.mouse.move(rect['x']+25,rect['y']+6)
        await self.page.mouse.down()
        await self.page.mouse.move(destination['x']+30,destination['y']+60,steps=6)
        self.assertEqual(await self.page.locator('.appointment-drag-ghost').count(),1)
        self.assertEqual(await self.page.locator('.resource-col.drop-target').count(),0)
        await self.page.keyboard.press('Escape')
        await self.page.mouse.up()
        self.assertEqual(self.posts,[])
        rect=await self.box(2)
        await self.page.mouse.move(rect['x']+25,rect['y']+6)
        await self.page.mouse.down()
        await self.page.mouse.move(destination['x']+30,destination['y']+60,steps=6)
        await self.page.mouse.up()
        await self.page.wait_for_function("data.appointments.find(a=>a.id===2).technician_id===2")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.posts[0][0],'/api/scheduler/appointments/2')
        self.assertEqual(self.posts[0][1]['start_at'],'2026-12-22T08:30')
        self.assertEqual(self.posts[0][1]['end_at'],'2026-12-22T09:00')
        self.assertEqual(self.data['appointments'][0],before[0])
        self.assertEqual(self.data['appointments'][2:],before[2:])

    async def test_resize_updates_only_selected_duration(self):
        rect=await self.box(1)
        await self.page.mouse.move(rect['x']+20,rect['y']+rect['height']-3)
        await self.page.mouse.down()
        await self.page.mouse.move(rect['x']+20,rect['y']+rect['height']-3+38,steps=5)
        await self.page.mouse.up()
        await self.page.wait_for_function("data.appointments.find(a=>a.id===1).end_at==='2026-12-22T10:30'")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.posts[0][1]['technician_id'],1)
        self.assertEqual(self.posts[0][1]['start_at'],'2026-12-22T08:30')

    async def test_blank_slot_and_cancelled_selection_do_not_select_entire_column(self):
        await self.page.locator('.grid-scroll').evaluate('(e)=>e.scrollTop=0')
        col=await self.page.locator('.resource-col[data-tech-id="2"]').bounding_box()
        slot=col['y']+160
        await self.page.mouse.click(col['x']+30,slot)
        self.assertEqual(await self.page.input_value('#appointmentId'),'')
        self.assertEqual(await self.page.input_value('#appointmentStart'),'08:30')
        self.assertEqual(float(await self.page.input_value('#appointmentDuration')),0.5)
        await self.page.evaluate('closeAppointment()')
        await self.page.mouse.move(col['x']+30,slot)
        await self.page.mouse.down()
        await self.page.keyboard.press('Escape')
        await self.page.mouse.up()
        self.assertEqual(await self.page.locator('.selection-block').count(),0)
        self.assertFalse(await self.page.locator('#appointmentModal').is_visible())
        self.assertEqual(self.posts,[])

    async def test_keyboard_and_ready_car_keep_their_own_actions(self):
        await self.page.locator('.appointment[data-id="3"]').scroll_into_view_if_needed()
        await self.page.locator('.appointment[data-id="3"]').focus()
        await self.page.keyboard.press('Enter')
        self.assertEqual(await self.page.input_value('#appointmentId'),'3')
        await self.page.evaluate('closeAppointment();window.readyOpened=[];openReadyVehicle=id=>readyOpened.push(id);void 0')
        await self.page.locator('.appointment[data-id="7"]').click(position={'x':20,'y':8})
        self.assertEqual(await self.page.evaluate('readyOpened'),[7])
        self.assertEqual(self.posts,[])

    async def test_live_refresh_during_click_keeps_the_selected_job(self):
        await self.page.locator('.appointment[data-id="4"]').scroll_into_view_if_needed()
        rect=await self.box(4)
        await self.page.mouse.move(rect['x']+20,rect['y']+7)
        await self.page.mouse.down()
        self.data['appointments'][0]['operations']='Actualizare de fundal'
        await self.page.evaluate('loadData({background:true})')
        self.assertEqual(await self.page.locator('.appointment-drag-ghost,.drop-target').count(),0)
        await self.page.mouse.up()
        self.assertEqual(await self.page.input_value('#appointmentId'),'4')
        self.assertEqual(self.posts,[])

    async def test_rejected_move_restores_the_original_job(self):
        self.reject_write=True
        before=copy.deepcopy(self.data['appointments'])
        rect=await self.box(2)
        destination=await self.page.locator('.resource-col[data-tech-id="2"]').bounding_box()
        await self.page.mouse.move(rect['x']+25,rect['y']+6)
        await self.page.mouse.down()
        await self.page.mouse.move(destination['x']+30,destination['y']+60,steps=6)
        await self.page.mouse.up()
        await self.page.wait_for_selector('#status[role="alert"]')
        self.assertIn('Interval ocupat',await self.page.inner_text('#status'))
        self.assertEqual(self.data['appointments'],before)
        self.assertAlmostEqual((await self.box(2))['x'],rect['x'])
        self.assertEqual(await self.page.locator('.moving,.appointment-drag-ghost,.drop-target').count(),0)


if __name__ == '__main__':
    unittest.main()
