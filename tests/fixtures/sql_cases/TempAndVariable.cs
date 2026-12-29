namespace Demo.Sql;

public class TempAndVariable
{
    public async Task Load()
    {
        await _db.QueryAsync<int>("DECLARE @tv TABLE (Id int); SELECT * INTO #tmp FROM dbo.Pedido; INSERT INTO @tv SELECT Id FROM #tmp; SELECT * FROM @tv v JOIN ##geral g ON g.Id = v.Id; DROP TABLE #tmp");
    }
}
